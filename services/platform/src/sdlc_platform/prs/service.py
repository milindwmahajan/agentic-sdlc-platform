import asyncio
from contextlib import nullcontext
from datetime import UTC, datetime
from uuid import uuid4

from temporalio.client import WorkflowExecutionStatus
from temporalio.common import WorkflowIDReusePolicy
from temporalio.exceptions import WorkflowAlreadyStartedError
from temporalio.service import RPCError, RPCStatusCode

from ..domain import digest
from ..live import diagnostics, tracing
from ..live.policy import GateError, profile, verify_evidence
from ..live.providers import GitHub
from ..storage import get_snapshot, reserve_live_run
from . import store


def classify(pr, base, baseline, candidate):
    if pr.get("merged"):
        state = "pr_merged"
    elif pr["state"] == "closed":
        state = "pr_closed_unmerged"
    elif pr.get("mergeable") is False or pr.get("mergeable_state") in ("dirty", "conflicting"):
        state = "pr_conflicted"
    elif base != baseline:
        state = "pr_behind_base"
    elif pr.get("mergeable") is None:
        state = "pr_status_pending"
    else:
        state = "pr_open_clean"
    return {
        "state": state,
        "head": pr["head"]["sha"],
        "base": base,
        "external_head": pr["head"]["sha"] != candidate,
        "merge_commit_sha": pr.get("merge_commit_sha") if pr.get("merged") else None,
        "merged_at": pr.get("merged_at"),
        "checked_at": datetime.now(UTC).isoformat(),
    }


def inspect(gh, run):
    if run.get("repository") != gh.repo or not run.get("pr"):
        raise GateError("Run has no PR in the configured repository")
    pr = gh.call("GET", f"pulls/{int(run['pr']['number'])}")
    if (
        pr["base"]["ref"] != profile()["branch"]
        or (pr["head"].get("repo") or {}).get("full_name", "").lower() != gh.repo.lower()
    ):
        raise GateError("PR repository or target branch changed; inspect GitHub manually")
    base = gh.call("GET", "git/ref/heads/" + profile()["branch"])["object"]["sha"]
    return pr, classify(pr, base, run["base"], run["candidate"])


def refresh(run_id):
    run = get_snapshot(run_id)
    if not run:
        raise GateError("Run not found")
    from ..repositories.context import for_slug

    with for_slug(run["repository"]), GitHub() as gh:
        _, observation = inspect(gh, run)
    saved = store.observe(run_id, observation)
    tracing.record_pr_feedback(run_id, observation)
    return saved


def request_recovery(run_id, expected_head, expected_base):
    run = get_snapshot(run_id)
    if (
        not run
        or not run.get("approved_plan")
        or run["state"] != "pr_opened"
        or not verify_evidence(run.get("evidence", []), run.get("candidate"))
    ):
        raise GateError("Recovery requires a published, approved run")
    with GitHub() as gh:
        pr, observation = inspect(gh, run)
    store.observe(run_id, observation)
    if observation["external_head"]:
        raise GateError("PR contains external commits. Recovery refused to protect human changes.")
    if observation["head"] != expected_head or observation["base"] != expected_base:
        raise GateError("PR or main changed since confirmation. Refresh before retrying.")
    if observation["state"] not in ("pr_behind_base", "pr_conflicted"):
        raise GateError("Only stale or conflicted open PRs can be recovered")
    from ..live.models import configuration

    current_models = {**configuration(), "roles": run["model_config"]["roles"], "selection_version": 1}
    request = {k: run[k] for k in ("title", "requirement", "criteria")}
    request.update(
        _model_config=current_models,
        _merge_policy={"mode": "manual", "revision": 0},
        _recovery={
            "parent_id": run_id,
            "head": expected_head,
            "base": expected_base,
            "old_base": run["base"],
            "branch": pr["head"]["ref"],
            "number": pr["number"],
            "approved_plan": run["plan"],
            "approved_plan_digest": run["approved_plan"],
        },
    )
    ticket = run.get("ticket")
    if ticket and ticket.get("provider"):
        request["_external_ticket"] = ticket
    elif ticket:
        request["issue_number"] = ticket["number"]
    from ..repositories.context import current, require_ready

    require_ready()
    if current.get():
        request["_repository_profile"] = current.get()
    request["_request_digest"] = digest(request)
    new_id = store.enqueue(run_id, observation, request, "live-" + str(uuid4()))
    return {
        "id": new_id,
        "message": "Recovery queued. Fresh plan approval is required; merge remains manual.",
    }


def request_retry(run_id: str, expected_revision: int) -> dict:
    run = get_snapshot(run_id)
    if (
        not run
        or run.get("mode") != "live"
        or run.get("state") not in ("needs_attention", "expired", "cancelled")
        or run.get("pr")
    ):
        raise GateError("Retry is only allowed for stopped pre-PR live runs")
    if run.get("revision") != expected_revision:
        raise GateError("Run changed; refresh before retrying")
    if run.get("reserved") or any(op["outcome"] == "unconfirmed" for op in run.get("operations", [])):
        raise GateError(
            "Unconfirmed charge or publication. Reconcile provider usage and GitHub before another run."
        )
    from ..live.catalog import resolve_selection
    from ..repositories.context import current, for_slug, require_ready
    from ..repositories.models import PILOT
    from ..storage import connection, get_model_profile, runner_health

    repo_slug = run.get("repository")
    if current.get() and repo_slug and current.get().get("repository") != repo_slug:
        raise GateError("Run belongs to another repository")
    ctx_mgr = (
        for_slug(repo_slug, ready=True)
        if repo_slug and repo_slug != PILOT and not current.get()
        else nullcontext()
    )
    with ctx_mgr:
        profile_data = require_ready()
        state = runner_health()
        if not state.get("ready") or not state.get("model_catalog"):
            raise GateError("Live runner or model configuration unavailable; check System health")
        saved = get_model_profile()
        selection = saved["selection"] or state["model_catalog"]["defaults"]
        current_models = resolve_selection(selection, state["model_catalog"], state["model_config"])
        backlog_item_id = run.get("backlog_item_id")
        approved_rev = run.get("approved_revision")
        if not backlog_item_id:
            with connection() as conn:
                linked = conn.execute(
                    "SELECT id, payload->>'approved_revision' FROM backlog_items WHERE payload->>'run_id'=%s",
                    (run_id,),
                ).fetchone()
            if linked:
                backlog_item_id = linked[0]
                if approved_rev is None and linked[1] is not None:
                    approved_rev = int(linked[1])
        request: dict = {
            "_model_config": current_models,
            "_merge_policy": {"mode": "manual", "revision": 0},
            "_retry_of": run_id,
        }
        if backlog_item_id:
            from ..backlog.dependencies import require as require_dependencies
            from ..backlog.models import as_ticket
            from ..backlog.store import Conflict, approved
            from ..backlog.store import get as get_backlog_item

            try:
                with connection() as conn:
                    item = get_backlog_item(backlog_item_id, conn)
                    approved(item, approved_rev)
                    require_dependencies(conn, item)
                    ticket_model = as_ticket(item)
            except (Conflict, ValueError) as exc:
                raise GateError(str(exc)) from None
            request.update(
                title=ticket_model.title,
                requirement=ticket_model.body,
                criteria=ticket_model.acceptance_criteria,
                issue_number=None,
                _external_ticket=ticket_model.model_dump(),
            )
        else:
            request.update({k: run[k] for k in ("title", "requirement", "criteria")})
            ticket = run.get("ticket")
            if ticket and ticket.get("provider"):
                request["_external_ticket"] = ticket
            elif ticket and ticket.get("number") is not None:
                request["issue_number"] = ticket["number"]
        if current.get() or profile_data:
            request["_repository_profile"] = current.get() or profile_data
        request["_request_digest"] = digest(request)
        new_id = store.enqueue(
            run_id,
            {"head": "retry", "base": "retry"},
            request,
            "live-" + str(uuid4()),
            backlog_item_id=backlog_item_id,
        )
    return {
        "id": new_id,
        "message": "Retry queued using current model settings. Same approved ticket revision preserved.",
    }


async def dispatch(client):
    for run_id, request in await asyncio.to_thread(store.pending):
        try:
            desc = await client.get_workflow_handle(run_id).describe()
        except RPCError as exc:
            if exc.status != RPCStatusCode.NOT_FOUND:
                continue
        else:
            if desc.status in WorkflowExecutionStatus:
                await asyncio.to_thread(store.started, run_id)
            continue
        if not await asyncio.to_thread(
            reserve_live_run,
            run_id,
            request["_request_digest"],
            request.get("_repository_profile", {}).get("repository"),
        ):
            continue
        try:
            await client.start_workflow(
                "LiveWorkflow",
                request,
                id=run_id,
                task_queue="sdlc-live",
                id_reuse_policy=WorkflowIDReusePolicy.REJECT_DUPLICATE,
            )
        except WorkflowAlreadyStartedError:
            pass
        except Exception:  # noqa: BLE001 -- retry the same durable ID after an ambiguous start
            diagnostics.emit("pr_recovery_dispatch_unconfirmed", run_id=run_id)
            continue
        await asyncio.to_thread(store.started, run_id)


async def reconciliation_loop(client):
    while True:
        try:
            for run in await asyncio.to_thread(store.open_runs):
                try:
                    await asyncio.to_thread(refresh, run["id"])
                except Exception:  # noqa: BLE001 -- do not leak provider details or stop other PRs
                    await asyncio.to_thread(
                        store.observe,
                        run["id"],
                        {
                            "error": "GitHub status unavailable. Refresh before taking action.",
                            "checked_at": datetime.now(UTC).isoformat(),
                        },
                    )
            await dispatch(client)
        except Exception:  # noqa: BLE001 -- durable requests remain queued across outages
            diagnostics.emit("pr_reconciliation_failed")
        await asyncio.sleep(60)

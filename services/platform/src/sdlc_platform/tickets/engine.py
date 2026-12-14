"""Durable dispatch reconciliation and opt-in local polling. No automatic approvals."""

import asyncio
import os
import time

from temporalio.common import WorkflowIDReusePolicy
from temporalio.exceptions import WorkflowAlreadyStartedError
from temporalio.service import RPCError, RPCStatusCode

from ..domain import digest
from ..live.catalog import resolve_selection
from ..live.policy import GateError
from ..live.spending import reservation
from ..storage import get_model_profile, reserve_live_run, runner_health
from . import store
from .broker import fresh_ticket, github_issues
from .models import readiness


async def dispatch_one(client):
    row = await asyncio.to_thread(store.claim)
    if not row:
        return
    from ..repositories.context import require_ready, scope

    if not row.get("repository_profile") and os.environ.get("SDLC_REPOSITORY_REGISTRY") == "1":
        from ..repositories.store import execution

        try:
            row["repository_profile"] = await asyncio.to_thread(execution, row["ticket"]["repository"], True)
        except ValueError as exc:
            await asyncio.to_thread(store.finish, row["id"], "blocked", str(exc))
            return
    with scope(row.get("repository_profile")):
        try:
            await asyncio.to_thread(require_ready)
        except ValueError as exc:
            await asyncio.to_thread(store.finish, row["id"], "blocked", str(exc))
            return
        await dispatch_row(client, row)


async def dispatch_row(client, row):
    run_id = row["id"]
    # Reconcile an ambiguous start before policy checks or any new reservation.
    try:
        await client.get_workflow_handle(run_id).describe()
    except RPCError as exc:
        if exc.status != RPCStatusCode.NOT_FOUND:
            await asyncio.to_thread(store.finish, run_id, "queued", "Temporal unavailable; retry pending")
            return
    else:
        await asyncio.to_thread(store.finish, run_id, "started")
        return
    policy = await asyncio.to_thread(store.config)
    automatic = row["source"] != "manual"
    try:
        t = await asyncio.to_thread(fresh_ticket, row["ticket"])
        if not readiness(t)["ready"]:
            raise ValueError("Ticket no longer passes readiness")
        if automatic and (
            policy["mode"] != "auto_plan_on_ready_label"
            or policy["revision"] != row["config_revision"]
            or policy["trigger_label"] not in t.labels
        ):
            raise ValueError("Trigger authorization changed; start manually if still required")
    except (ValueError, RuntimeError) as exc:
        await asyncio.to_thread(store.finish, run_id, "blocked", str(exc))
        return
    state = await asyncio.to_thread(runner_health)
    if state.get("model_unavailable") and not row["dispatch"]:
        await asyncio.to_thread(store.finish, run_id, "blocked", state["reason"])
        return
    if not state.get("ready"):
        await asyncio.to_thread(store.finish, run_id, "queued", "Waiting for configured live runner")
        return
    dispatch = row["dispatch"]
    if not dispatch:
        saved = await asyncio.to_thread(get_model_profile)
        selection = saved["selection"] or state["model_catalog"]["defaults"]
        try:
            config = resolve_selection(selection, state["model_catalog"], state["model_config"])
            reservation(row.get("repository_profile") or {}, config)
        except GateError as exc:
            await asyncio.to_thread(
                store.finish,
                run_id,
                "blocked",
                f"{exc}. Check project models and credentials, then start the ticket again.",
            )
            return
        data = {
            "title": t.title,
            "requirement": t.body,
            "criteria": t.acceptance_criteria,
            "issue_number": None,
            "_external_ticket": t.model_dump(),
            "_intake_automatic": automatic,
            "_intake_config_revision": row["config_revision"],
            "_model_config": config,
            "_merge_policy": {"mode": "manual", "revision": 0},
        }
        if row.get("repository_profile"):
            data["_repository_profile"] = row["repository_profile"]
        dispatch = {**data, "_request_digest": digest(data)}
        dispatch = await asyncio.to_thread(store.freeze_dispatch, run_id, dispatch)
    if not await asyncio.to_thread(reserve_live_run, run_id, dispatch["_request_digest"]):
        await asyncio.to_thread(store.finish, run_id, "queued", "Waiting for the active repository run")
        return
    try:
        await client.start_workflow(
            "LiveWorkflow",
            dispatch,
            id=run_id,
            task_queue="sdlc-live",
            id_reuse_policy=WorkflowIDReusePolicy.REJECT_DUPLICATE,
        )
    except WorkflowAlreadyStartedError:
        pass
    except Exception:  # noqa: BLE001 -- leave durable intent for reconciliation, never re-key
        await asyncio.to_thread(
            store.finish, run_id, "queued", "Start outcome unconfirmed; reconciling same run ID"
        )
        return
    await asyncio.to_thread(store.finish, run_id, "started")


async def intake_loop(client):
    from ..repositories import store as repositories
    from ..repositories.context import for_slug

    next_poll = {}
    while True:
        try:
            failed = []
            for repo in await asyncio.to_thread(repositories.listing):
                if repo["status"] != "ready":
                    continue
                try:
                    with for_slug(repo["slug"], ready=True):
                        policy = await asyncio.to_thread(store.config)
                        if policy["mode"] == "auto_plan_on_ready_label" and time.monotonic() >= next_poll.get(
                            repo["slug"], 0
                        ):
                            next_poll[repo["slug"]] = time.monotonic() + policy["poll_interval"]
                            tickets = await asyncio.to_thread(github_issues)
                            for t in tickets:
                                await asyncio.to_thread(store.observe, t, "poll")
                except Exception:  # noqa: BLE001 -- one provider failure must not starve other repositories
                    failed.append(repo["slug"])
            from ..dispatch import dispatch_one as dispatch_direct

            await dispatch_direct(client)
            await dispatch_one(client)
            await asyncio.to_thread(
                store.watcher,
                {
                    "message": "Intake unavailable for: " + ", ".join(failed)
                    if failed
                    else "Repository intake watchers available",
                    "error": bool(failed),
                },
            )
        except Exception:  # noqa: BLE001 -- durable intents remain queued
            await asyncio.to_thread(
                store.watcher,
                {
                    "error": True,
                    "message": "Repository intake check failed; inspect readiness and provider access.",
                },
            )
        await asyncio.sleep(10)

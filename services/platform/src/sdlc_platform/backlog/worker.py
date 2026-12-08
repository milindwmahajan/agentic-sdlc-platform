import asyncio
import os

from ..live import diagnostics, prompts, tracing
from ..live.catalog import resolve_selection
from ..live.models import Model, configuration
from ..live.policy import GateError, profile
from ..live.providers import GitHub
from ..storage import get_model_profile, runner_health
from ..tickets.broker import github_issues
from ..tickets.models import fingerprint
from ..tickets.providers import PROVIDERS
from ..tickets.store import config as intake_config
from . import store
from .models import AIResult, check


def draft_with_ai(job):
    p = job["payload"]
    epic = job.get("kind") == "epic_ai"
    from ..epics.models import Proposal

    if p["repository"] != profile()["repository"]:
        raise GateError("Repository profile changed")
    with GitHub() as gh:
        base = gh.base()
        files = gh.files(base["tree"])
    issues = github_issues()
    saved = get_model_profile()
    health = runner_health()
    if not health.get("ready"):
        raise GateError("Planning model unavailable; manual authoring remains available")
    selection = saved["selection"] or health["model_catalog"]["defaults"]
    config = resolve_selection(selection, health["model_catalog"], configuration())
    existing = store.listing()["items"]
    prior = [i for i in existing if i.get("session_id") == p.get("session_id") and p.get("session_id")]
    context = {
        "_model_config": config,
        "idea": p.get("goal") if epic else p["idea"],
        "prior_proposal": p.get("proposal"),
        "existing_backlog": [
            {"id": i["id"], "title": i["draft"]["title"], "state": i["state"]} for i in existing
        ],
        "clarifications": p["answers"],
        "prior_drafts": [i["draft"] for i in prior][-5:],
        "base_sha": base["sha"],
        "stack_adapter": profile().get("stack_adapter", "python-pytest-ruff"),
        "repository_context": {
            k: v[:12000] for k, v in files.items() if k == "README.md" or k.startswith("src/")
        },
        "existing_open_issues": [{"key": i.key, "title": i.title, "body": i.body[:1000]} for i in issues][
            :100
        ],
        "issues_truncated": len(issues) > 100,
        "output_schema": Proposal.model_json_schema() if epic else AIResult.model_json_schema(),
    }
    instruction = prompts.get_prompt("epic_architect" if epic else "backlog_architect").instructions
    job_id = str(job.get("id") or "adhoc")
    job_kind = job.get("kind") or "ai"
    with tracing.activity_span(
        f"job-{job_id}",
        job_kind,
        repository=p.get("repository"),
        inputs={"kind": job_kind, "repository": p.get("repository")},
    ) as span:
        result, usage = Model().complete(
            "planner",
            instruction,
            context,
        )
        span.set_outputs({"has_usage": bool(usage), "kind": job_kind})
    if epic:
        return Proposal.model_validate(result).model_dump(), {
            "usage": usage,
            "base_sha": base["sha"],
            "context_digest": fingerprint(context),
            "existing_issues_checked": len(issues),
            "model_selection": selection,
        }
    drafts = [d.model_dump() for d in AIResult.model_validate(result).drafts]
    for d in drafts:
        fake = {
            "id": "validation",
            "repository": p["repository"],
            "revision": 1,
            "draft": d,
            "updated_at": store.now(),
        }
        reasons = check(fake)["reasons"]
        if reasons and not d["questions"]:
            d["questions"] = ["Resolve readiness finding: " + r for r in reasons][:10]
    return drafts, {
        "usage": usage,
        "base_sha": base["sha"],
        "stack_adapter": profile().get("stack_adapter", "python-pytest-ruff"),
        "existing_issues_checked": len(issues),
        "context_digest": fingerprint(context),
        "message": "Drafts require product-owner review and ticket approval.",
    }


def process(job):
    from ..repositories.context import require_ready, scope

    try:
        selected_profile = job["payload"].get("_repository_profile")
        if selected_profile is None and os.environ.get("SDLC_REPOSITORY_REGISTRY") == "1":
            from ..repositories.store import execution

            repo = job["payload"].get("repository") or job["payload"].get("ticket", {}).get("repository")
            selected_profile = execution(repo, ready=True)
        with scope(selected_profile):
            require_ready()
            return scoped_process(job)
    except GateError as exc:
        store.finish(job, "failed", {"message": str(exc)})


def scoped_process(job):
    try:
        if job["kind"] == "epic_ai":
            from ..epics.store import finish

            proposal, evidence = draft_with_ai(job)
            finish(job, proposal, evidence)
            return
        if job["kind"] == "ai":
            drafts, result = draft_with_ai(job)
            store.finish(job, "completed", result, drafts)
            return
        p = job["payload"]
        i = store.get(p["item_id"])
        store.approved(i, p["revision"])
        if p["ticket"]["repository"] != profile()["repository"]:
            raise GateError("Repository profile changed")
        marker = f"<!-- sdlc-backlog:{p['item_id']}:{p['revision']} -->"
        labels = [intake_config()["trigger_label"]] if p["mark_ready"] else []
        result = PROVIDERS["github"].publish_approved(
            p["ticket"], marker, labels, p.get("reconcile_only", False)
        )
        status = result.pop("status")
        store.finish(job, status, result)
    except Exception as exc:  # noqa: BLE001 -- never retry a potentially billed or externally committed operation
        message = (
            str(exc)
            if isinstance(exc, (GateError, store.Conflict))
            else "Operation failed or response invalid; no automatic retry. Manual editing remains available."
        )
        store.finish(job, "uncertain" if job["kind"] == "publish" else "failed", {"message": message})


async def backlog_loop():
    while True:
        try:
            job = await asyncio.to_thread(store.claim)
            if job:
                await asyncio.to_thread(process, job)
        except Exception:  # noqa: BLE001 -- durable state remains recoverable; never log secrets or provider bodies
            diagnostics.emit("backlog_worker_failed")
        await asyncio.sleep(5)

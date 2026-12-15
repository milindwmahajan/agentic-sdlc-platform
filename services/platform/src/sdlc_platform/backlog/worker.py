import asyncio
import os
from typing import Any

from pydantic import ValidationError

from ..live import diagnostics, prompts, tracing
from ..live.catalog import resolve_selection
from ..live.models import InvalidProviderOutput, Model, configuration
from ..live.policy import GateError, profile
from ..live.providers import GitHub
from ..live.staging import scoped_path
from ..stacks import adapter, get_adapter, is_test
from ..storage import get_model_profile, runner_health
from ..tickets.broker import github_issues
from ..tickets.models import fingerprint
from ..tickets.providers import PROVIDERS
from ..tickets.store import config as intake_config
from . import store
from .models import AIResult, check

_SIZE_ALIASES = {"s": "S", "small": "S", "m": "M", "medium": "M", "l": "L", "large": "L"}


def _clean_str_list(values: Any) -> list[str]:
    if not isinstance(values, list):
        return []
    return [v.strip() for v in values if isinstance(v, str) and v.strip()]


def build_planning_context(
    files: dict[str, str],
    repo_profile: dict,
    *,
    max_total_chars: int = 60_000,
) -> tuple[list[str], dict[str, str]]:
    """Build workspace-scoped repository tree and bounded planning file context."""
    stack_id = adapter(repo_profile)
    spec = get_adapter(stack_id)
    workspace_root = repo_profile.get("workspace_root", "")
    scoped_files: list[tuple[int, int, str, str]] = []
    tree: list[str] = []
    for path in sorted(files):
        rel = scoped_path(path, workspace_root)
        if rel is None:
            continue
        tree.append(rel)
        name = rel.rsplit("/", 1)[-1].upper()
        if name.startswith("README") or spec.is_manifest(rel):
            scoped_files.append((0, 8_000, rel, files[path]))
        elif rel.startswith(("docs/", "adr/", "specs/")):
            scoped_files.append((1, 4_000, rel, files[path]))
        elif is_test(rel, stack_id, ""):
            scoped_files.append((3, 4_000, rel, files[path]))
        elif rel.startswith("src/") or rel.endswith(tuple(spec.source_suffixes)):
            scoped_files.append((2, 8_000, rel, files[path]))
    selected: dict[str, str] = {}
    used = 0
    for _tier, per_limit, rel, text in sorted(scoped_files, key=lambda item: (item[0], item[2])):
        remaining = max_total_chars - used
        if remaining <= 0:
            break
        snippet = text[: min(per_limit, remaining)]
        selected[rel] = snippet
        used += len(snippet)
    return tree[:300], selected


def normalize_ai_proposal(raw: Any) -> Any:
    """Normalize minor LLM formatting noise before strict Proposal schema validation."""
    if not isinstance(raw, dict):
        return raw
    cleaned = dict(raw)
    cleaned["questions"] = _clean_str_list(cleaned.get("questions", []))
    if isinstance(cleaned.get("rationale"), str):
        cleaned["rationale"] = cleaned["rationale"].strip()[:2000]
    tickets = []
    for item in cleaned.get("tickets") or []:
        if not isinstance(item, dict):
            tickets.append(item)
            continue
        t = dict(item)
        if isinstance(t.get("key"), str):
            t["key"] = t["key"].strip()
        if isinstance(t.get("priority"), str):
            t["priority"] = t["priority"].strip().lower()
        if isinstance(t.get("size"), str):
            sz = t["size"].strip().lower()
            t["size"] = None if not sz else _SIZE_ALIASES.get(sz, t["size"].strip())
        if isinstance(t.get("duplicate_notes"), str):
            t["duplicate_notes"] = t["duplicate_notes"].strip()[:1000]
        t["likely_files"] = _clean_str_list(t.get("likely_files", []))[:12]
        if isinstance(t.get("blocked_by"), list):
            t["blocked_by"] = [
                {
                    **dep,
                    **({"key": dep["key"].strip()} if isinstance(dep.get("key"), str) else {}),
                    **({"reason": dep["reason"].strip()[:500]} if isinstance(dep.get("reason"), str) else {}),
                }
                if isinstance(dep, dict)
                else dep
                for dep in t["blocked_by"]
            ]
        if isinstance(t.get("draft"), dict):
            d = dict(t["draft"])
            for field in ("title", "requirement", "out_of_scope", "dependencies", "constraints"):
                if isinstance(d.get(field), str):
                    d[field] = d[field].strip()
            d["acceptance_criteria"] = _clean_str_list(d.get("acceptance_criteria", []))[:12]
            d["questions"] = _clean_str_list(d.get("questions", []))[:10]
            d["blocked_by"] = []
            t["draft"] = d
        tickets.append(t)
    cleaned["tickets"] = tickets
    risks = []
    for item in cleaned.get("risks") or []:
        if not isinstance(item, dict):
            risks.append(item)
            continue
        r = dict(item)
        if isinstance(r.get("severity"), str):
            r["severity"] = r["severity"].strip().lower()
        for field in ("failure", "mitigation", "verification", "owner"):
            if isinstance(r.get(field), str):
                r[field] = r[field].strip()
        r["affects"] = _clean_str_list(r.get("affects", []))[:10]
        risks.append(r)
    cleaned["risks"] = risks
    return cleaned


class RejectedProposal(GateError):
    """Preserve a completed call without storing the rejected model content."""

    def __init__(self, error, usage):
        # Extra field names and validation inputs can contain arbitrary model output.
        codes = sorted({item["type"] for item in error.errors(include_input=False, include_url=False)})
        super().__init__(
            f"Model output failed schema validation ({error.error_count()} errors, {', '.join(codes[:5])}). No automatic retry. Manual editing remains available."
        )
        self.record = usage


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
    repo_profile = profile()
    repo_tree, repo_context = build_planning_context(files, repo_profile)
    context = {
        "_model_config": config,
        "_billing_scope": {
            "job": "backlog/" + str(job["id"]) if job.get("id") else None,
            "repository": p["repository"],
            "epic": p.get("epic_id"),
        },
        "idea": p.get("goal") if epic else p["idea"],
        "prior_proposal": p.get("proposal"),
        "existing_backlog": [
            {"id": i["id"], "title": i["draft"]["title"], "state": i["state"]} for i in existing
        ],
        "clarifications": p["answers"],
        "prior_drafts": [i["draft"] for i in prior][-5:],
        "base_sha": base["sha"],
        "stack_adapter": repo_profile.get("stack_adapter", "python-pytest-ruff"),
        "repository_tree": repo_tree,
        "repository_context": repo_context,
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
        normalized = normalize_ai_proposal(result)
        try:
            proposal = Proposal.model_validate(normalized).model_dump()
        except ValidationError as exc:
            raise RejectedProposal(exc, usage) from None
        return proposal, {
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
    except (RejectedProposal, InvalidProviderOutput) as exc:
        store.finish(job, "failed", {"message": str(exc), "usage": exc.record})
    except Exception as exc:  # noqa: BLE001 -- never retry a potentially billed or externally committed operation
        if isinstance(exc, (GateError, store.Conflict)):
            message = str(exc)
        elif isinstance(exc, ValidationError):
            message = (
                f"Model output failed schema validation ({exc.error_count()} errors); "
                "no automatic retry. Manual editing remains available."
            )
        else:
            message = (
                "Operation failed or response invalid; no automatic retry. Manual editing remains available."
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

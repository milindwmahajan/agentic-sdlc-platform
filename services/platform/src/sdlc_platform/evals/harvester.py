"""Closed-loop failure harvester exporting scrubbed production failures into draft eval cases."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

from ..live.policy import GateError
from ..live.tracing import scrub


def _safe_slug(value: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_-]+", "-", value).strip("-").lower()
    return cleaned[:48] or "unknown"


def classify_failure_run(run_record: dict[str, Any]) -> str | None:
    """Map closed-loop outcome feedback signals to the target evaluation suite."""
    feedback = run_record.get("feedback") or {}
    if feedback.get("human_plan_approved") == 0:
        return "planner_quality"
    if (feedback.get("repair_cycles_used") or 0) >= 2:
        return "repair_loop"
    if feedback.get("security_review_passed") == 0:
        return "security_review"
    if feedback.get("code_review_passed") == 0 or (
        feedback.get("pr_published") == 1 and feedback.get("pr_merged") == 0
    ):
        return "code_review"
    return None


def build_sanitized_fixture(run_record: dict[str, Any]) -> dict[str, Any] | None:
    """Convert a failing production trace record into a scrubbed pending-review draft eval case."""
    suite = classify_failure_run(run_record)
    if suite is None:
        return None

    run_id = str(run_record.get("run_id") or run_record.get("id") or "unknown")
    clean_inputs = scrub(run_record.get("inputs") or {}, mode="scrubbed")
    clean_output = scrub(run_record.get("outputs") or {}, mode="scrubbed")
    clean_feedback = scrub(run_record.get("feedback") or {}, mode="scrubbed")
    clean_meta = scrub(run_record.get("metadata") or {}, mode="scrubbed")

    trigger = "human_plan_rejected"
    if suite == "repair_loop":
        trigger = "repair_cycles_ge_2"
    elif suite == "security_review":
        trigger = "security_review_failed"
    elif clean_feedback.get("code_review_passed") == 0:
        trigger = "code_review_failed"
    elif suite == "code_review":
        trigger = "pr_published_unmerged"

    return {
        "id": f"harvest-{suite.replace('_', '-')}-{_safe_slug(run_id)}",
        "suite": suite,
        "review_status": "pending_human_review",
        "description": f"Harvested from run {run_id} ({trigger}); requires human verification before promotion.",
        "source_run_id": run_id,
        "trigger": trigger,
        "feedback": clean_feedback,
        "metadata": clean_meta,
        "inputs": clean_inputs,
        "reference_outputs": {
            "review_required": True,
            "expected_stack": clean_meta.get("stack", "python-pytest-ruff"),
        },
        "observed_output": clean_output,
    }


def harvest_from_records(
    records: list[dict[str, Any]], *, out_dir: Path | None = None
) -> list[dict[str, Any]]:
    """Filter qualifying production failures, deduplicate by source_run_id, and optionally write JSON drafts."""
    harvested: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    if out_dir is not None:
        out_dir.mkdir(parents=True, exist_ok=True)

    for rec in records:
        fixture = build_sanitized_fixture(rec)
        if fixture is None or fixture["source_run_id"] in seen_ids:
            continue
        seen_ids.add(fixture["source_run_id"])
        if out_dir is not None:
            target = out_dir / f"{fixture['id']}.json"
            target.write_text(json.dumps(fixture, indent=2) + "\n", encoding="utf-8")
        harvested.append(fixture)
    return harvested


def harvest_from_langsmith(
    *,
    project: str | None = None,
    limit: int = 50,
    out_dir: Path | None = None,
    client: Any = None,
) -> list[dict[str, Any]]:
    """Query LangSmith root runs and feedback scores to harvest scrubbed failure drafts."""
    if client is None:
        from langsmith import Client

        if not os.environ.get("LANGSMITH_API_KEY", "").strip():
            raise GateError("Configure LANGSMITH_API_KEY before harvesting LangSmith runs")
        client = Client()

    proj = project or os.environ.get("LANGSMITH_PROJECT", "agentic-sdlc-platform")
    runs = list(client.list_runs(project_name=proj, is_root=True, limit=limit))
    if not runs:
        return []

    feedback_by_run: dict[str, dict[str, Any]] = {}
    for fb in client.list_feedback(run_ids=[r.id for r in runs]):
        rid = str(getattr(fb, "run_id", ""))
        key = getattr(fb, "key", None)
        score = getattr(fb, "score", None)
        if rid and key:
            feedback_by_run.setdefault(rid, {})[key] = score

    records: list[dict[str, Any]] = []
    for run in runs:
        rid = str(run.id)
        records.append(
            {
                "run_id": rid,
                "inputs": getattr(run, "inputs", None) or {},
                "outputs": getattr(run, "outputs", None) or {},
                "metadata": getattr(run, "extra", None) or {},
                "feedback": feedback_by_run.get(rid, {}),
            }
        )
    return harvest_from_records(records, out_dir=out_dir)

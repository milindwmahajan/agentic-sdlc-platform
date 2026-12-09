"""Dataset loading, dry-run/live LangSmith evaluation runner, and Markdown reporting."""

from __future__ import annotations

import json
import os
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from ..epics.models import Proposal
from ..live import prompts
from ..live.models import Model, configuration
from ..live.policy import GateError, Plan, Review
from .evaluators import SUITE_EVALUATORS

SUITES = ("security_review", "code_review", "planner_quality", "epic_architect")
_DATASETS_DIR = Path(__file__).with_name("datasets")


def load_dataset(suite: str) -> list[dict[str, Any]]:
    if suite not in SUITES:
        raise ValueError(f"Unknown eval suite: {suite}")
    path = _DATASETS_DIR / f"{suite}.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _build_prompt_and_context(
    suite: str,
    inputs: dict[str, Any],
    *,
    model_config: dict[str, Any],
) -> tuple[str, str, dict[str, Any]]:
    if suite in {"security_review", "code_review"}:
        role = suite
        spec = prompts.get_prompt(suite)
        context = {
            "_model_config": model_config,
            "requirement": inputs["requirement"],
            "criteria": inputs["criteria"],
            "source": inputs["files"],
            "baseline_source": {},
            "output_schema": Review.model_json_schema(),
        }
        return role, spec.instructions, context

    if suite == "epic_architect":
        role = "planner"
        spec = prompts.get_prompt("epic_architect")
        context = {
            "_model_config": model_config,
            "idea": inputs["goal"],
            "prior_proposal": None,
            "existing_backlog": [],
            "clarifications": [],
            "prior_drafts": [],
            "repository_tree": inputs.get("repository_tree", []),
            "repository_context": inputs.get("repository_context", {}),
            "existing_open_issues": inputs.get("existing_open_issues", []),
            "issues_truncated": False,
            "output_schema": Proposal.model_json_schema(),
        }
        return role, spec.instructions, context

    role = "planner"
    spec = prompts.get_prompt("planner_default")
    context = {
        "_model_config": model_config,
        "requirement": inputs["requirement"],
        "criteria": inputs["criteria"],
        "source": inputs.get("files", {}),
        "output_schema": Plan.model_json_schema(),
        "acceptance_criteria": [
            {"id": f"AC-{i + 1}", "requirement": c} for i, c in enumerate(inputs["criteria"])
        ],
    }
    return role, spec.instructions, context


def _eval_model_config(provider: str, model: str, reasoning_effort: str | None = None) -> dict[str, Any]:
    try:
        base = configuration()
    except GateError:
        base = {
            "roles": {},
            "max_output_tokens": 4096,
            "max_calls": 10,
            "max_repairs": 3,
            "max_context_bytes": 360000,
            "prompt_version": "eval-v1",
        }
    role_entry: dict[str, Any] = {"provider": provider, "model": model}
    if reasoning_effort:
        role_entry["reasoning_effort"] = reasoning_effort
    roles = {
        role: dict(role_entry)
        for role in ("planner", "implementer", "test_author", "code_review", "security_review")
    }
    return {**base, "roles": roles}


def _sync_langsmith_dataset(client: Any, suite: str, cases: list[dict[str, Any]]) -> str:
    dataset_name = f"sdlc-studio-{suite.replace('_', '-')}"
    if client.has_dataset(dataset_name=dataset_name):
        dataset = client.read_dataset(dataset_name=dataset_name)
    else:
        dataset = client.create_dataset(
            dataset_name=dataset_name,
            description=f"SDLC Studio curated offline benchmark for {suite}",
        )
    existing = {(ex.metadata or {}).get("case_id") for ex in client.list_examples(dataset_id=dataset.id)}
    missing = [c for c in cases if c["id"] not in existing]
    if missing:
        client.create_examples(
            inputs=[c["inputs"] for c in missing],
            outputs=[c["reference_outputs"] for c in missing],
            metadata=[{"case_id": c["id"], "description": c["description"]} for c in missing],
            dataset_id=dataset.id,
        )
    return dataset_name


def _summarize_case_scores(
    suite: str, case_results: list[dict[str, Any]], latencies: list[float], tokens: list[int]
) -> dict[str, Any]:
    total = len(case_results)
    metrics: dict[str, float] = {}
    if total:
        keys = list(case_results[0]["scores"].keys())
        for key in keys:
            metrics[key] = round(sum(c["scores"][key]["score"] for c in case_results) / total * 100, 1)

    false_positives = 0
    negatives = 0
    for c in case_results:
        ref = c["reference_outputs"]
        if suite in {"security_review", "code_review"} and ref.get("expected_status") == "passed":
            negatives += 1
            if c["scores"]["review_verdict"]["score"] < 1.0:
                false_positives += 1
        elif suite == "planner_quality" and not ref.get("expect_questions"):
            negatives += 1
            if c["scores"]["planner_question_discipline"]["score"] < 1.0:
                false_positives += 1
        elif suite == "epic_architect" and not ref.get("expect_epic_questions"):
            negatives += 1
            if c["scores"]["epic_question_discipline"]["score"] < 1.0:
                false_positives += 1

    fpr = round((false_positives / negatives) * 100, 1) if negatives else 0.0
    sorted_lat = sorted(latencies)
    p50_ms = round(sorted_lat[len(sorted_lat) // 2], 1) if sorted_lat else 0.0
    return {
        "total": total,
        "metrics": metrics,
        "false_positive_rate": fpr,
        "p50_latency_ms": p50_ms,
        "total_tokens": sum(tokens),
    }


def run_suite(
    suite: str,
    *,
    mode: Literal["dry-run", "live"] = "dry-run",
    provider: str = "openai",
    model: str = "gpt-4.1",
    reasoning_effort: str | None = None,
    experiment_prefix: str | None = None,
    client: Any = None,
) -> dict[str, Any]:
    cases = load_dataset(suite)
    evaluators = SUITE_EVALUATORS[suite]
    case_results: list[dict[str, Any]] = []
    latencies: list[float] = []
    tokens: list[int] = []

    if mode == "dry-run":
        for case in cases:
            started = time.monotonic()
            outputs = case["dry_run_output"]
            scores = {
                res["key"]: res for res in (ev(outputs, case["reference_outputs"]) for ev in evaluators)
            }
            latencies.append((time.monotonic() - started) * 1000)
            case_results.append(
                {
                    "id": case["id"],
                    "description": case["description"],
                    "scores": scores,
                    "reference_outputs": case["reference_outputs"],
                }
            )
        summary = _summarize_case_scores(suite, case_results, latencies, tokens)
        return {
            "suite": suite,
            "mode": "dry-run",
            "model": "fixture-dry-run",
            "experiment_name": None,
            "cases": case_results,
            **summary,
        }

    if mode != "live":
        raise ValueError(f"Unsupported eval mode: {mode}")

    if client is None:
        from langsmith import Client

        if not os.environ.get("LANGSMITH_API_KEY", "").strip():
            raise GateError("Configure LANGSMITH_API_KEY before running live evaluations")
        client = Client()

    from langsmith.evaluation import evaluate

    dataset_name = _sync_langsmith_dataset(client, suite, cases)
    model_cfg = _eval_model_config(provider, model, reasoning_effort)
    runner_model = Model()
    recorded: list[dict[str, Any]] = []

    def target(inputs: dict[str, Any]) -> dict[str, Any]:
        role, instructions, context = _build_prompt_and_context(suite, inputs, model_config=model_cfg)
        started = time.monotonic()
        try:
            data, usage = runner_model.complete(role, instructions, context)
            latencies.append((time.monotonic() - started) * 1000)
            total_tok = (usage.get("usage") or {}).get("total_tokens")
            if isinstance(total_tok, int):
                tokens.append(total_tok)
            return data
        except Exception as exc:  # noqa: BLE001 -- record failed model attempt in eval row
            latencies.append((time.monotonic() - started) * 1000)
            return {"_error": type(exc).__name__}

    prefix = experiment_prefix or f"{suite}-{provider}-{model}"
    exp_results = evaluate(
        target,
        data=dataset_name,
        evaluators=evaluators,
        experiment_prefix=prefix,
        metadata={"suite": suite, "provider": provider, "model": model, "reasoning_effort": reasoning_effort},
        max_concurrency=2,
        client=client,
    )
    for row in exp_results:
        eval_items = row["evaluation_results"]["results"]
        scores = {
            r.key: {"key": r.key, "score": float(r.score or 0.0), "comment": r.comment or ""}
            for r in eval_items
        }
        ex = row["example"]
        meta = getattr(ex, "metadata", None) or {}
        recorded.append(
            {
                "id": meta.get("case_id", str(getattr(ex, "id", "unknown"))),
                "description": meta.get("description", ""),
                "scores": scores,
                "reference_outputs": ex.outputs,
            }
        )

    summary = _summarize_case_scores(suite, recorded, latencies, tokens)
    return {
        "suite": suite,
        "mode": "live",
        "model": f"{provider}/{model}",
        "experiment_name": getattr(exp_results, "experiment_name", prefix),
        "cases": recorded,
        **summary,
    }


def render_markdown_report(results: list[dict[str, Any]]) -> str:
    lines = [
        "# SDLC Studio Evaluation Report",
        "",
        f"Generated: {datetime.now(UTC).isoformat()}",
        "",
        "| Suite | Mode | Model | Cases | Schema % | Verdict / AC Map % | Recall / Q-Discipline % | False Positive % | p50 (ms) | Tokens |",
        "|---|---|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for res in results:
        m = res["metrics"]
        if res["suite"] == "planner_quality":
            primary = m.get("planner_ac_mapping", 0.0)
            secondary = m.get("planner_question_discipline", 0.0)
        elif res["suite"] == "epic_architect":
            primary = m.get("epic_dag_valid", 0.0)
            secondary = m.get("epic_question_discipline", 0.0)
        else:
            primary = m.get("review_verdict", 0.0)
            secondary = m.get("defect_recall", 0.0)
        lines.append(
            f"| `{res['suite']}` | {res['mode']} | `{res['model']}` | {res['total']} | "
            f"{m.get('schema_valid', 0.0):.1f}% | {primary:.1f}% | {secondary:.1f}% | "
            f"{res['false_positive_rate']:.1f}% | {res['p50_latency_ms']:.1f} | {res['total_tokens']} |"
        )
    lines.append("")
    return "\n".join(lines)

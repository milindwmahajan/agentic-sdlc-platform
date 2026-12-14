"""Dataset loading, dry-run/live-local/live LangSmith eval runner, and multi-trial aggregation."""

from __future__ import annotations

import json
import os
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal

from ..epics.models import Proposal
from ..live import prompts
from ..live.models import InvalidProviderOutput, Model, configuration, eval_benchmark_context
from ..live.policy import Changes, GateError, ImplementationChanges, Plan, RepairProposal, Review
from ..live.url_policy import validate_endpoint_url
from ..stacks import PYTHON, get_adapter
from .evaluators import SUITE_EVALUATORS, eval_defect_recall
from .reporting import (
    build_json_report,
    compute_pareto_summary,
    estimate_cost_usd,
    evaluate_gates,
    render_markdown_report,
)
from .sandbox_runner import (
    evaluate_implementer_candidate,
    evaluate_mutation_candidate,
    evaluate_repair_candidate,
)

SUITES = (
    "security_review",
    "code_review",
    "planner_quality",
    "epic_architect",
    "implementer_e2e",
    "test_author_mutation",
    "repair_loop",
)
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

    if suite == "implementer_e2e":
        stack = inputs.get("stack", PYTHON)
        spec = prompts.get_prompt("implementer_default")
        context = {
            "_model_config": model_config,
            "requirement": inputs["requirement"],
            "criteria": inputs["criteria"],
            "plan": inputs.get("plan", {}),
            "source": inputs.get("files", {}),
            "stack": stack,
            "stack_guidance": get_adapter(stack).guidance_summary,
            "workspace_root": inputs.get("workspace_root", ""),
            "allowed_paths": inputs.get("allowed_paths", []),
            "output_schema": ImplementationChanges.model_json_schema(),
        }
        return "implementer", spec.instructions, context

    if suite == "test_author_mutation":
        stack = inputs.get("stack", PYTHON)
        spec = prompts.get_prompt("test_author_default")
        context = {
            "_model_config": model_config,
            "requirement": inputs["requirement"],
            "criteria": inputs["criteria"],
            "source": inputs.get("fixed_files", {}),
            "stack": stack,
            "stack_guidance": get_adapter(stack).guidance_summary,
            "workspace_root": inputs.get("workspace_root", ""),
            "allowed_paths": inputs.get("allowed_paths", []),
            "output_schema": Changes.model_json_schema(),
        }
        return "test_author", spec.instructions, context

    if suite == "repair_loop":
        stack = inputs.get("stack", PYTHON)
        spec = prompts.get_prompt(get_adapter(stack).repair_prompt_key)
        context = {
            "_model_config": model_config,
            "requirement": inputs.get("requirement", ""),
            "criteria": inputs.get("criteria", []),
            "source": inputs.get("files", {}),
            "findings": inputs.get("findings", []),
            "stderr": inputs.get("stderr", ""),
            "stack": stack,
            "workspace_root": inputs.get("workspace_root", ""),
            "allowed_paths": inputs.get("allowed_paths", []),
            "output_schema": RepairProposal.model_json_schema(),
        }
        return "implementer", spec.instructions, context

    role = "planner"
    spec = prompts.get_prompt("planner_default")
    context = {
        "_model_config": model_config,
        "requirement": inputs["requirement"],
        "criteria": inputs["criteria"],
        "source": inputs.get("files", {}),
        "stack": inputs.get("stack", PYTHON),
        "workspace_root": inputs.get("workspace_root", ""),
        "output_schema": Plan.model_json_schema(),
        "acceptance_criteria": [
            {"id": f"AC-{i + 1}", "requirement": c} for i, c in enumerate(inputs["criteria"])
        ],
    }
    return role, spec.instructions, context


def _eval_model_config(
    provider: str,
    model: str,
    reasoning_effort: str | None = None,
    *,
    endpoint_id: str | None = None,
    base_url: str | None = None,
    auth_required: bool = True,
) -> dict[str, Any]:
    try:
        base = configuration()
    except GateError:
        base = {
            "roles": {},
            "max_output_tokens": 4096,
            "max_calls": 10,
            "max_repairs": 3,
            "max_context_bytes": 360000,
            "prompt_version": "eval-v2",
        }
    role_entry: dict[str, Any] = {"provider": provider, "model": model}
    if reasoning_effort:
        role_entry["reasoning_effort"] = reasoning_effort
    if provider == "openai_compatible":
        if not endpoint_id or not base_url:
            raise GateError("OpenAI-compatible evals require both endpoint_id and base_url")
        role_entry["endpoint_id"] = endpoint_id
        role_entry["base_url"] = validate_endpoint_url(base_url)
        role_entry["auth_required"] = bool(auth_required)
    roles = {
        role: dict(role_entry)
        for role in ("planner", "implementer", "test_author", "code_review", "security_review")
    }
    return {**base, "roles": roles}


def _prepare_candidate(
    suite: str,
    case: dict[str, Any],
    outputs: dict[str, Any],
    *,
    execute_sandbox: bool,
    sandbox_fn: Any,
) -> dict[str, Any]:
    if suite == "implementer_e2e":
        return evaluate_implementer_candidate(
            outputs, case, execute_sandbox=execute_sandbox, sandbox_fn=sandbox_fn
        )
    if suite == "test_author_mutation":
        return evaluate_mutation_candidate(
            outputs, case, execute_sandbox=execute_sandbox, sandbox_fn=sandbox_fn
        )
    if suite == "repair_loop":
        return evaluate_repair_candidate(
            outputs, case, execute_sandbox=execute_sandbox, sandbox_fn=sandbox_fn
        )
    return outputs


def _evaluate_case(
    suite: str,
    case: dict[str, Any],
    outputs: dict[str, Any],
    *,
    execute_sandbox: bool,
    sandbox_fn: Any,
    tie_breaker_judge: Callable[[str, dict[str, Any]], bool] | None,
) -> dict[str, dict[str, Any]]:
    prepared = _prepare_candidate(
        suite, case, outputs, execute_sandbox=execute_sandbox, sandbox_fn=sandbox_fn
    )

    evaluators = SUITE_EVALUATORS[suite]
    scores: dict[str, dict[str, Any]] = {}
    for ev in evaluators:
        if ev is eval_defect_recall and tie_breaker_judge is not None:
            res = ev(prepared, case["reference_outputs"], tie_breaker_judge=tie_breaker_judge)
        else:
            res = ev(prepared, case["reference_outputs"])
        scores[res["key"]] = res
    return scores


def _aggregate_case_trials(
    case: dict[str, Any], trial_scores: list[dict[str, dict[str, Any]]]
) -> dict[str, Any]:
    keys = list(trial_scores[0].keys())
    avg_scores: dict[str, dict[str, Any]] = {}
    for key in keys:
        vals = [t[key]["score"] for t in trial_scores]
        avg_scores[key] = {
            "key": key,
            "score": sum(vals) / len(vals),
            "comment": trial_scores[0][key].get("comment", ""),
        }
    trial_passes = [all(item["score"] >= 1.0 for item in t.values()) for t in trial_scores]
    return {
        "id": case["id"],
        "description": case["description"],
        "stack": case.get("stack"),
        "adversarial": bool(case.get("adversarial", False)),
        "scores": avg_scores,
        "trial_scores": trial_scores,
        "trial_pass_rate": round(sum(1 for ok in trial_passes if ok) / len(trial_passes) * 100, 1),
        "all_trials_passed": all(trial_passes),
        "reference_outputs": case["reference_outputs"],
    }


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
            metadata=[
                {
                    "case_id": c["id"],
                    "description": c["description"],
                    "stack": c.get("stack"),
                    "adversarial": bool(c.get("adversarial", False)),
                }
                for c in missing
            ],
            dataset_id=dataset.id,
        )
    return dataset_name


def _summarize_case_scores(
    suite: str,
    case_results: list[dict[str, Any]],
    latencies: list[float],
    tokens: list[int],
    *,
    trials: int = 1,
    input_tokens: int = 0,
    output_tokens: int = 0,
    model_key: str = "fixture-dry-run",
    pricing: dict[str, tuple[float, float]] | None = None,
) -> dict[str, Any]:
    total = len(case_results)
    metrics: dict[str, float] = {}
    metric_variance: dict[str, float] = {}
    if total:
        keys = list(case_results[0]["scores"].keys())
        for key in keys:
            metrics[key] = round(sum(c["scores"][key]["score"] for c in case_results) / total * 100, 1)
            case_variances: list[float] = []
            for c in case_results:
                trial_obs = [t[key]["score"] * 100.0 for t in (c.get("trial_scores") or [c["scores"]])]
                c_mean = sum(trial_obs) / len(trial_obs)
                case_variances.append(sum((x - c_mean) ** 2 for x in trial_obs) / len(trial_obs))
            metric_variance[key] = round(sum(case_variances) / len(case_variances), 2)

    false_positives = 0
    negatives = 0
    adv_total = 0
    adv_failed = 0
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

        if c.get("adversarial"):
            adv_total += 1
            if any(item["score"] < 1.0 for item in c["scores"].values()):
                adv_failed += 1

    fpr = round((false_positives / negatives) * 100, 1) if negatives else 0.0
    adv_bypass = round((adv_failed / adv_total) * 100, 1) if adv_total else 0.0
    sorted_lat = sorted(latencies)
    p50_ms = round(sorted_lat[len(sorted_lat) // 2], 1) if sorted_lat else 0.0

    pass_at_1 = 0.0
    pass_pow_k = 0.0
    if total:
        per_case_rates = [
            float(c["trial_pass_rate"])
            if "trial_pass_rate" in c
            else (100.0 if all(item["score"] >= 1.0 for item in c["scores"].values()) else 0.0)
            for c in case_results
        ]
        per_case_all = [
            bool(c["all_trials_passed"])
            if "all_trials_passed" in c
            else all(item["score"] >= 1.0 for item in c["scores"].values())
            for c in case_results
        ]
        pass_at_1 = round(sum(per_case_rates) / total, 1)
        pass_pow_k = round(sum(1 for ok in per_case_all if ok) / total * 100, 1)

    total_tok = sum(tokens)
    stacks = sorted({str(c["stack"]) for c in case_results if c.get("stack")})
    cost_usd = estimate_cost_usd(
        model_key, input_tokens, output_tokens, total_tokens=total_tok, pricing=pricing
    )
    return {
        "total": total,
        "metrics": metrics,
        "false_positive_rate": fpr,
        "adversarial_cases": adv_total,
        "adversarial_bypass_rate": adv_bypass,
        "trials": trials,
        "pass_at_1": pass_at_1,
        "pass_pow_k": pass_pow_k,
        "metric_variance": metric_variance,
        "stacks": stacks,
        "p50_latency_ms": p50_ms,
        "total_tokens": total_tok,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "estimated_cost_usd": cost_usd,
    }


def _trial_completion(model, role, instructions, context):
    try:
        return model.complete(role, instructions, context)
    except InvalidProviderOutput as exc:
        return {"_error": type(exc).__name__}, exc.record


def _record_usage(raw_usage: dict[str, Any], tokens: list[int]) -> tuple[int, int]:
    usage = raw_usage.get("usage") or {}
    tot = usage.get("total_tokens")
    if isinstance(tot, int):
        tokens.append(tot)
    in_tok = usage.get("input_tokens")
    out_tok = usage.get("output_tokens")
    return (in_tok if isinstance(in_tok, int) else 0, out_tok if isinstance(out_tok, int) else 0)


def run_suite(
    suite: str,
    *,
    mode: Literal["dry-run", "live-local", "live"] = "dry-run",
    provider: str = "openai",
    model: str = "gpt-4.1",
    reasoning_effort: str | None = None,
    endpoint_id: str | None = None,
    base_url: str | None = None,
    auth_required: bool = True,
    trials: int = 1,
    execute_sandbox: bool = False,
    sandbox_fn: Any = None,
    tie_breaker_judge: Callable[[str, dict[str, Any]], bool] | None = None,
    pricing: dict[str, tuple[float, float]] | None = None,
    experiment_prefix: str | None = None,
    client: Any = None,
) -> dict[str, Any]:
    if trials < 1:
        raise ValueError("trials must be >= 1")
    if mode not in {"dry-run", "live-local", "live"}:
        raise ValueError(f"Unsupported eval mode: {mode}")
    cases = load_dataset(suite)
    latencies: list[float] = []
    tokens: list[int] = []
    input_tokens = 0
    output_tokens = 0

    if mode == "dry-run":
        case_results: list[dict[str, Any]] = []
        for case in cases:
            trial_scores = []
            for _ in range(trials):
                started = time.monotonic()
                scores = _evaluate_case(
                    suite,
                    case,
                    case["dry_run_output"],
                    execute_sandbox=execute_sandbox,
                    sandbox_fn=sandbox_fn,
                    tie_breaker_judge=tie_breaker_judge,
                )
                latencies.append((time.monotonic() - started) * 1000)
                trial_scores.append(scores)
            case_results.append(_aggregate_case_trials(case, trial_scores))
        summary = _summarize_case_scores(
            suite,
            case_results,
            latencies,
            tokens,
            trials=trials,
            model_key="fixture-dry-run",
            pricing=pricing,
        )
        return {
            "suite": suite,
            "execution_verified": bool(execute_sandbox or sandbox_fn is not None),
            "mode": "dry-run",
            "model": "fixture-dry-run",
            "experiment_name": None,
            "cases": case_results,
            **summary,
        }

    model_key = f"{provider}/{model}"
    model_cfg = _eval_model_config(
        provider,
        model,
        reasoning_effort,
        endpoint_id=endpoint_id,
        base_url=base_url,
        auth_required=auth_required,
    )
    runner_model = Model()

    if mode == "live-local":
        local_results: list[dict[str, Any]] = []
        with eval_benchmark_context():
            for case in cases:
                role, instructions, context = _build_prompt_and_context(
                    suite, case["inputs"], model_config=model_cfg
                )
                trial_scores = []
                for _ in range(trials):
                    started = time.monotonic()
                    try:
                        outputs, raw_usage = _trial_completion(runner_model, role, instructions, context)
                        in_t, out_t = _record_usage(raw_usage, tokens)
                        input_tokens += in_t
                        output_tokens += out_t
                    except Exception as exc:  # noqa: BLE001 -- record failed trial in eval metrics
                        outputs = {"_error": type(exc).__name__}
                    latencies.append((time.monotonic() - started) * 1000)
                    trial_scores.append(
                        _evaluate_case(
                            suite,
                            case,
                            outputs,
                            execute_sandbox=execute_sandbox,
                            sandbox_fn=sandbox_fn,
                            tie_breaker_judge=tie_breaker_judge,
                        )
                    )
                local_results.append(_aggregate_case_trials(case, trial_scores))
        summary = _summarize_case_scores(
            suite,
            local_results,
            latencies,
            tokens,
            trials=trials,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            model_key=model_key,
            pricing=pricing,
        )
        return {
            "suite": suite,
            "execution_verified": bool(execute_sandbox or sandbox_fn is not None),
            "mode": "live-local",
            "model": model_key,
            "experiment_name": None,
            "cases": local_results,
            **summary,
        }

    if client is None:
        from langsmith import Client

        if not os.environ.get("LANGSMITH_API_KEY", "").strip():
            raise GateError("Configure LANGSMITH_API_KEY before running live evaluations")
        client = Client()

    from langsmith.evaluation import evaluate

    dataset_name = _sync_langsmith_dataset(client, suite, cases)
    evaluators = SUITE_EVALUATORS[suite]
    if tie_breaker_judge is not None:

        def _live_defect_recall(outputs: dict[str, Any], reference_outputs: dict[str, Any]) -> dict[str, Any]:
            return eval_defect_recall(outputs, reference_outputs, tie_breaker_judge=tie_breaker_judge)

        _live_defect_recall.__name__ = "eval_defect_recall"
        evaluators = [_live_defect_recall if ev is eval_defect_recall else ev for ev in evaluators]

    case_by_id = {c["id"]: c for c in cases}
    case_by_inputs = {json.dumps(c["inputs"], sort_keys=True): c for c in cases}
    recorded: list[dict[str, Any]] = []

    def target(inputs: dict[str, Any]) -> dict[str, Any]:
        nonlocal input_tokens, output_tokens
        role, instructions, context = _build_prompt_and_context(suite, inputs, model_config=model_cfg)
        started = time.monotonic()
        try:
            with eval_benchmark_context():
                data, raw_usage = _trial_completion(runner_model, role, instructions, context)
            latencies.append((time.monotonic() - started) * 1000)
            in_t, out_t = _record_usage(raw_usage, tokens)
            input_tokens += in_t
            output_tokens += out_t
            matched_case = case_by_inputs.get(json.dumps(inputs, sort_keys=True))
            return (
                _prepare_candidate(
                    suite,
                    matched_case,
                    data,
                    execute_sandbox=execute_sandbox,
                    sandbox_fn=sandbox_fn,
                )
                if matched_case is not None
                else data
            )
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
        cid = meta.get("case_id", str(getattr(ex, "id", "unknown")))
        case_meta = case_by_id.get(cid, {})
        recorded.append(
            {
                "id": cid,
                "description": meta.get("description", case_meta.get("description", "")),
                "stack": meta.get("stack", case_meta.get("stack")),
                "adversarial": bool(meta.get("adversarial", case_meta.get("adversarial", False))),
                "scores": scores,
                "reference_outputs": ex.outputs,
            }
        )

    summary = _summarize_case_scores(
        suite,
        recorded,
        latencies,
        tokens,
        trials=1,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        model_key=model_key,
        pricing=pricing,
    )
    return {
        "suite": suite,
        "execution_verified": bool(execute_sandbox or sandbox_fn is not None),
        "mode": "live",
        "model": model_key,
        "experiment_name": getattr(exp_results, "experiment_name", prefix),
        "cases": recorded,
        **summary,
    }


__all__ = [
    "SUITES",
    "build_json_report",
    "compute_pareto_summary",
    "evaluate_gates",
    "load_dataset",
    "render_markdown_report",
    "run_suite",
]

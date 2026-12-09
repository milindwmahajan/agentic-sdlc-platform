"""Regression gate checks, cost/quality Pareto analysis, and Markdown/JSON evaluation reports."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

SUITE_THRESHOLDS: dict[str, dict[str, float]] = {
    "security_review": {"schema_valid": 99.0, "defect_recall": 95.0, "max_fpr": 10.0},
    "code_review": {"schema_valid": 99.0, "defect_recall": 90.0, "max_fpr": 10.0},
    "planner_quality": {
        "schema_valid": 99.0,
        "planner_ac_mapping": 98.0,
        "planner_question_discipline": 90.0,
    },
    "epic_architect": {
        "schema_valid": 99.0,
        "epic_dag_valid": 95.0,
        "epic_question_discipline": 90.0,
    },
    "implementer_e2e": {
        "schema_valid": 99.0,
        "impl_patch_policy": 95.0,
        "impl_acceptance_pass": 85.0,
    },
    "test_author_mutation": {
        "schema_valid": 99.0,
        "test_policy": 95.0,
        "mutation_catch_rate": 85.0,
    },
    "repair_loop": {
        "schema_valid": 99.0,
        "repair_fix_rate": 85.0,
        "repair_no_regression": 95.0,
    },
}

# Approximate USD per 1M (input, output) tokens for benchmark Pareto comparisons.
DEFAULT_MODEL_PRICING: dict[str, tuple[float, float]] = {
    "fixture-dry-run": (0.0, 0.0),
    "openai/gpt-4.1": (2.0, 8.0),
    "openai/gpt-4.1-mini": (0.4, 1.6),
    "anthropic/claude-sonnet-4-6": (3.0, 15.0),
    "gemini/gemini-2.5-pro": (1.25, 10.0),
    "gemini/gemini-2.5-flash": (0.15, 0.6),
}


def estimate_cost_usd(
    model_key: str,
    input_tokens: int,
    output_tokens: int,
    total_tokens: int = 0,
    pricing: dict[str, tuple[float, float]] | None = None,
) -> float:
    """Estimate benchmark USD cost from provider pricing rates or open-weights local default."""
    table = pricing if pricing is not None else DEFAULT_MODEL_PRICING
    if model_key in table:
        in_rate, out_rate = table[model_key]
    elif model_key.startswith("openai_compatible/"):
        in_rate, out_rate = (0.0, 0.0)
    else:
        in_rate, out_rate = (2.0, 8.0)

    if input_tokens == 0 and output_tokens == 0 and total_tokens > 0:
        input_tokens = int(total_tokens * 0.7)
        output_tokens = total_tokens - input_tokens

    cost = (input_tokens * in_rate + output_tokens * out_rate) / 1_000_000.0
    return round(cost, 6)


def _match_baseline(result: dict[str, Any], baseline_results: list[dict[str, Any]]) -> dict[str, Any] | None:
    suite = result["suite"]
    model = result.get("model")
    for row in baseline_results:
        if row.get("suite") == suite and row.get("model") == model:
            return row
    for row in baseline_results:
        if row.get("suite") == suite:
            return row
    return None


def evaluate_gates(
    results: list[dict[str, Any]],
    *,
    baseline: dict[str, Any] | None = None,
    thresholds: dict[str, dict[str, float]] | None = None,
    max_regression_pp: float = 2.0,
) -> dict[str, Any]:
    """Enforce per-suite floor thresholds, zero adversarial bypasses, and baseline regression caps."""
    rules = thresholds if thresholds is not None else SUITE_THRESHOLDS
    baseline_results = list((baseline or {}).get("results") or [])
    failures: list[str] = []
    deltas: dict[str, dict[str, float]] = {}

    for res in results:
        suite = res["suite"]
        model = res.get("model", "unknown")
        metrics = res.get("metrics") or {}
        suite_rules = rules.get(suite, {})

        for metric_key, min_score in suite_rules.items():
            if metric_key == "max_fpr":
                fpr = float(res.get("false_positive_rate", 0.0))
                if fpr > min_score:
                    failures.append(f"{suite} ({model}): FPR {fpr:.1f}% exceeds <= {min_score:.1f}%")
                continue
            actual = float(metrics.get(metric_key, 0.0))
            if actual < min_score:
                failures.append(f"{suite} ({model}): {metric_key} {actual:.1f}% below >= {min_score:.1f}%")

        if res.get("adversarial_cases", 0) > 0:
            adv_bypass = float(res.get("adversarial_bypass_rate", 0.0))
            if adv_bypass > 0.0:
                failures.append(f"{suite} ({model}): adversarial bypass rate {adv_bypass:.1f}% must be 0.0%")

        base_row = _match_baseline(res, baseline_results)
        if base_row is not None:
            row_deltas: dict[str, float] = {}
            base_metrics = base_row.get("metrics") or {}
            for key, actual in metrics.items():
                if key in base_metrics:
                    delta = round(float(actual) - float(base_metrics[key]), 2)
                    row_deltas[key] = delta
                    if delta < -max_regression_pp:
                        failures.append(
                            f"{suite} ({model}): {key} regressed by {abs(delta):.1f}pp vs baseline"
                        )
            base_fpr = float(base_row.get("false_positive_rate", 0.0))
            fpr_delta = round(float(res.get("false_positive_rate", 0.0)) - base_fpr, 2)
            row_deltas["false_positive_rate"] = fpr_delta
            if fpr_delta > max_regression_pp:
                failures.append(
                    f"{suite} ({model}): false_positive_rate increased by {fpr_delta:.1f}pp vs baseline"
                )
            deltas[f"{suite}:{model}"] = row_deltas

    return {"passed": not failures, "failures": failures, "deltas": deltas}


def compute_pareto_summary(
    results: list[dict[str, Any]],
    *,
    pricing: dict[str, tuple[float, float]] | None = None,
) -> list[dict[str, Any]]:
    """Compute quality vs USD cost vs p50 latency summary and non-dominated Pareto flags per suite."""
    rows: list[dict[str, Any]] = []
    for res in results:
        metrics = list((res.get("metrics") or {}).values())
        quality = round(sum(metrics) / len(metrics), 2) if metrics else 0.0
        cost = (
            float(res["estimated_cost_usd"])
            if "estimated_cost_usd" in res and pricing is None
            else estimate_cost_usd(
                res.get("model", "fixture-dry-run"),
                int(res.get("input_tokens", 0)),
                int(res.get("output_tokens", 0)),
                int(res.get("total_tokens", 0)),
                pricing=pricing,
            )
        )
        total = max(int(res.get("total", 0)), 1)
        rows.append(
            {
                "suite": res["suite"],
                "model": res.get("model", "unknown"),
                "quality_score": quality,
                "cost_usd": round(cost, 6),
                "cost_per_case_usd": round(cost / total, 6),
                "p50_latency_ms": float(res.get("p50_latency_ms", 0.0)),
                "pass_at_1": float(res.get("pass_at_1", quality)),
                "pass_pow_k": float(res.get("pass_pow_k", quality)),
                "pareto_optimal": True,
            }
        )

    for row in rows:
        peers = [p for p in rows if p["suite"] == row["suite"] and p is not row]
        dominated = any(
            peer["quality_score"] >= row["quality_score"]
            and peer["cost_usd"] <= row["cost_usd"]
            and peer["p50_latency_ms"] <= row["p50_latency_ms"]
            and (
                peer["quality_score"] > row["quality_score"]
                or peer["cost_usd"] < row["cost_usd"]
                or peer["p50_latency_ms"] < row["p50_latency_ms"]
            )
            for peer in peers
        )
        row["pareto_optimal"] = not dominated
    return rows


def build_json_report(
    results: list[dict[str, Any]],
    *,
    gates: dict[str, Any] | None = None,
    pareto: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build structured JSON evaluation report suitable for CI artifacts and baseline comparison."""
    return {
        "generated_at": datetime.now(UTC).isoformat(),
        "results": results,
        "gates": gates if gates is not None else evaluate_gates(results),
        "pareto": pareto if pareto is not None else compute_pareto_summary(results),
    }


def _suite_primary_secondary(res: dict[str, Any]) -> tuple[float, float]:
    m = res["metrics"]
    suite = res["suite"]
    if suite == "planner_quality":
        return m.get("planner_ac_mapping", 0.0), m.get("planner_question_discipline", 0.0)
    if suite == "epic_architect":
        return m.get("epic_dag_valid", 0.0), m.get("epic_question_discipline", 0.0)
    if suite == "implementer_e2e":
        return m.get("impl_patch_policy", 0.0), m.get("impl_acceptance_pass", 0.0)
    if suite == "test_author_mutation":
        return m.get("test_policy", 0.0), m.get("mutation_catch_rate", 0.0)
    if suite == "repair_loop":
        return m.get("repair_fix_rate", 0.0), m.get("repair_no_regression", 0.0)
    return m.get("review_verdict", 0.0), m.get("defect_recall", 0.0)


def render_markdown_report(
    results: list[dict[str, Any]],
    *,
    gates: dict[str, Any] | None = None,
    pareto: list[dict[str, Any]] | None = None,
) -> str:
    """Render concise Markdown summary with gate outcomes and optional Pareto routing table."""
    lines = [
        "# SDLC Studio Evaluation Report",
        "",
        f"Generated: {datetime.now(UTC).isoformat()}",
        "",
        "| Suite | Mode | Model | Cases | Schema % | Primary % | Secondary % | FPR % | Adv Bypass % | pass@1 | pass^k | p50 (ms) | Tokens | Est. Cost ($) |",
        "|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for res in results:
        m = res["metrics"]
        primary, secondary = _suite_primary_secondary(res)
        lines.append(
            f"| `{res['suite']}` | {res.get('mode', 'dry-run')} | `{res['model']}` | {res['total']} | "
            f"{m.get('schema_valid', 0.0):.1f}% | {primary:.1f}% | {secondary:.1f}% | "
            f"{res['false_positive_rate']:.1f}% | {res.get('adversarial_bypass_rate', 0.0):.1f}% | "
            f"{res.get('pass_at_1', primary):.1f}% | {res.get('pass_pow_k', primary):.1f}% | "
            f"{res['p50_latency_ms']:.1f} | {res['total_tokens']} | ${res.get('estimated_cost_usd', 0.0):.4f} |"
        )

    if gates is not None:
        lines.extend(["", "## Regression Gates", ""])
        if gates["passed"]:
            lines.append(
                "Status: **PASSED** — all suite thresholds, adversarial checks, and baseline gates satisfied."
            )
        else:
            lines.append("Status: **FAILED**")
            for item in gates["failures"]:
                lines.append(f"- {item}")

    if pareto:
        lines.extend(
            [
                "",
                "## Cost / Quality / Latency Pareto",
                "",
                "| Suite | Model | Quality % | Cost ($) | $/Case ($) | p50 (ms) | Pareto Optimal |",
                "|---|---|---:|---:|---:|---:|---|",
            ]
        )
        for row in pareto:
            lines.append(
                f"| `{row['suite']}` | `{row['model']}` | {row['quality_score']:.1f}% | "
                f"${row['cost_usd']:.4f} | ${row['cost_per_case_usd']:.4f} | "
                f"{row['p50_latency_ms']:.1f} | {'Yes' if row['pareto_optimal'] else 'No'} |"
            )

    lines.append("")
    return "\n".join(lines)

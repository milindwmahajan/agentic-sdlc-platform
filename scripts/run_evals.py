"""CLI for running SDLC Studio offline/live-local/live evaluations and gating regressions."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from sdlc_platform.evals import (
    SUITES,
    build_json_report,
    compute_pareto_summary,
    evaluate_gates,
    render_markdown_report,
    run_suite,
)
from sdlc_platform.live.prompts import push_prompts_to_hub


def _parse_models(args: argparse.Namespace) -> list[tuple[str, str]]:
    if not args.models:
        return [(args.provider, args.model)]
    specs: list[tuple[str, str]] = []
    for raw in args.models.split(","):
        item = raw.strip()
        if not item:
            continue
        if ":" not in item:
            raise ValueError(f"Model spec must use provider:model format, got {item!r}")
        prov, mod = item.split(":", 1)
        specs.append((prov.strip(), mod.strip()))
    return specs or [(args.provider, args.model)]


def _load_pricing(path: str) -> dict[str, tuple[float, float]] | None:
    if not path:
        return None
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    return {str(k): (float(v[0]), float(v[1])) for k, v in raw.items()}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run SDLC Studio evaluation suites and promotion gates")
    parser.add_argument("--suite", choices=[*SUITES, "all"], default="all")
    parser.add_argument("--mode", choices=["dry-run", "live-local", "live"], default="dry-run")
    parser.add_argument("--provider", default="openai")
    parser.add_argument("--model", default="gpt-4.1")
    parser.add_argument("--models", default="", help="Comma-separated provider:model specs for benchmarks")
    parser.add_argument("--reasoning-effort", choices=["low", "medium", "high"], default=None)
    parser.add_argument("--endpoint-id", default=None)
    parser.add_argument("--base-url", default=None)
    parser.add_argument("--no-auth", action="store_true")
    parser.add_argument("--trials", type=int, default=1)
    parser.add_argument("--baseline", default="", help="Baseline JSON report path for regression gating")
    parser.add_argument(
        "--pricing-file", default="", help="Optional JSON mapping model -> [in_rate, out_rate]"
    )
    parser.add_argument("--execute-sandbox", action="store_true")
    parser.add_argument("--experiment-prefix", default=None)
    parser.add_argument("--report", default="")
    parser.add_argument("--json-out", default="")
    parser.add_argument("--push-prompts", action="store_true")
    args = parser.parse_args(argv)

    if args.push_prompts:
        pushed = push_prompts_to_hub()
        print(f"Synced {len(pushed)} prompts to LangSmith Prompt Hub.")

    selected = list(SUITES) if args.suite == "all" else [args.suite]
    model_specs = _parse_models(args)
    pricing = _load_pricing(args.pricing_file)
    baseline_data: dict[str, Any] | None = (
        json.loads(Path(args.baseline).read_text(encoding="utf-8")) if args.baseline else None
    )

    results = [
        run_suite(
            suite,
            mode=args.mode,
            provider=prov,
            model=mod,
            reasoning_effort=args.reasoning_effort,
            endpoint_id=args.endpoint_id,
            base_url=args.base_url,
            auth_required=not args.no_auth,
            trials=args.trials,
            execute_sandbox=args.execute_sandbox,
            pricing=pricing,
            experiment_prefix=args.experiment_prefix,
        )
        for prov, mod in model_specs
        for suite in selected
    ]
    pareto = compute_pareto_summary(results, pricing=pricing)
    gates = evaluate_gates(results, baseline=baseline_data)
    report = render_markdown_report(results, gates=gates, pareto=pareto)
    print(report)

    if args.report:
        target = Path(args.report)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(report, encoding="utf-8")
        print(f"Wrote evaluation report to {target}")

    if args.json_out:
        json_target = Path(args.json_out)
        json_target.parent.mkdir(parents=True, exist_ok=True)
        payload = build_json_report(results, gates=gates, pareto=pareto)
        json_target.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        print(f"Wrote JSON report to {json_target}")

    dry_perfect = all(
        all(score == 100.0 for score in res["metrics"].values()) and res["false_positive_rate"] == 0.0
        for res in results
    )
    ok = gates["passed"] and (args.mode != "dry-run" or dry_perfect)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())

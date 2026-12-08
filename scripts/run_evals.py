"""CLI for running SDLC Studio offline evaluations and syncing versioned prompts."""

from __future__ import annotations

import argparse
from pathlib import Path

from sdlc_platform.evals import SUITES, render_markdown_report, run_suite
from sdlc_platform.live.prompts import push_prompts_to_hub


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run SDLC Studio offline LangSmith evaluation suites")
    parser.add_argument("--suite", choices=[*SUITES, "all"], default="all")
    parser.add_argument("--mode", choices=["dry-run", "live"], default="dry-run")
    parser.add_argument("--provider", default="openai")
    parser.add_argument("--model", default="gpt-4.1")
    parser.add_argument("--reasoning-effort", choices=["low", "medium", "high"], default=None)
    parser.add_argument("--experiment-prefix", default=None)
    parser.add_argument("--report", default="")
    parser.add_argument("--push-prompts", action="store_true")
    args = parser.parse_args(argv)

    if args.push_prompts:
        pushed = push_prompts_to_hub()
        print(f"Synced {len(pushed)} prompts to LangSmith Prompt Hub.")

    selected = list(SUITES) if args.suite == "all" else [args.suite]
    results = [
        run_suite(
            suite,
            mode=args.mode,
            provider=args.provider,
            model=args.model,
            reasoning_effort=args.reasoning_effort,
            experiment_prefix=args.experiment_prefix,
        )
        for suite in selected
    ]
    report = render_markdown_report(results)
    print(report)

    if args.report:
        target = Path(args.report)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(report, encoding="utf-8")
        print(f"Wrote evaluation report to {target}")

    all_perfect = all(all(score == 100.0 for score in res["metrics"].values()) for res in results)
    return 0 if (args.mode != "dry-run" or all_perfect) else 1


if __name__ == "__main__":
    raise SystemExit(main())

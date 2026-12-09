"""Offline seeded-defect, planning, sandbox execution, Pareto reporting, and failure harvesting."""

from .reporting import (
    DEFAULT_MODEL_PRICING,
    SUITE_THRESHOLDS,
    build_json_report,
    compute_pareto_summary,
    estimate_cost_usd,
    evaluate_gates,
    render_markdown_report,
)
from .runner import SUITES, load_dataset, run_suite

__all__ = [
    "DEFAULT_MODEL_PRICING",
    "SUITES",
    "SUITE_THRESHOLDS",
    "build_json_report",
    "compute_pareto_summary",
    "estimate_cost_usd",
    "evaluate_gates",
    "load_dataset",
    "render_markdown_report",
    "run_suite",
]

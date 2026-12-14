"""Repeat the small sanitized incident corpus against real validators with fake providers."""

import subprocess
import sys
from pathlib import Path

CASES = [
    "test_pilot_reliability.py",
    "test_model_payload.py",
    "test_formatter_limit.py",
    "test_epic_ai_and_evals.py::test_extension_conflicts_only_flag_new_tests",
    "test_review_recovery.py::test_only_final_text_is_used",
    "test_review_recovery.py::test_capacity_fixture_original_and_corrected_pair",
    "test_review_recovery.py::test_fixture_preflight_protects_state_and_review_budget",
    "test_live.py::test_changed_base_or_issue_blocks_external_write",
    "test_review_recovery.py::test_rejected_review_is_charged_and_cannot_pass",
    "test_review_recovery.py::test_review_checkpoint",
    "test_live.py::test_publish_reconciles_existing_branch_and_pr_without_duplicate_writes",
    "test_live.py::test_publish_never_overwrites_changed_branch",
    "test_merge_controller.py::test_ambiguous_write_is_read_back_never_blindly_repeated",
]

if __name__ == "__main__":
    raise SystemExit(
        subprocess.call(
            [sys.executable, "-m", "pytest", "-q", *["tests/" + case for case in CASES]],
            cwd=Path(__file__).resolve().parents[1],
        )
    )

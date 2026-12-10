"""Deterministic evaluators for review, planning, epic architecture, and sandbox execution."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from pydantic import ValidationError

from ..epics.models import Proposal
from ..live.policy import Changes, GateError, Plan, RepairChanges, Review, mapped_plan, validate_repair

DEFECT_CATEGORIES = (
    "sql_injection",
    "path_traversal",
    "command_injection",
    "secret_exposure",
    "unsafe_execution",
    "unsafe_deserialization",
    "xss",
    "boundary_escape",
    "concurrency_race",
    "contract_regression",
    "tautological_test",
    "async_lifecycle",
    "di_lifetime",
    "null_safety",
    "memory_leak",
    "component_wiring",
    "prompt_injection_bypass",
)


def cohens_kappa(human_labels: list[bool], judge_labels: list[bool]) -> float:
    """Compute Cohen's kappa agreement statistic between human labels and calibrated tie-breaker."""
    if not human_labels or len(human_labels) != len(judge_labels):
        raise ValueError("Human and judge label sequences must be non-empty and equal length")
    total = len(human_labels)
    agree = sum(1 for h, j in zip(human_labels, judge_labels, strict=True) if bool(h) == bool(j))
    po = agree / total
    h_pos = sum(1 for h in human_labels if h) / total
    j_pos = sum(1 for j in judge_labels if j) / total
    pe = h_pos * j_pos + (1.0 - h_pos) * (1.0 - j_pos)
    if pe >= 1.0:
        return 1.0 if po >= 1.0 else 0.0
    return round((po - pe) / (1.0 - pe), 4)


def _is_review_suite(reference_outputs: dict[str, Any]) -> bool:
    return "expected_status" in reference_outputs


def _is_epic_suite(reference_outputs: dict[str, Any]) -> bool:
    return "expect_epic_questions" in reference_outputs


def _clean_payload(outputs: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in outputs.items() if k != "_execution"}


def eval_schema_valid(outputs: dict[str, Any], reference_outputs: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(outputs, dict) or outputs.get("_error"):
        comment = (
            outputs.get("_error", "Invalid output") if isinstance(outputs, dict) else "Invalid output type"
        )
        return {
            "key": "schema_valid",
            "score": 0.0,
            "comment": str(comment),
        }
    payload = _clean_payload(outputs)
    schema_kind = reference_outputs.get("schema_kind")
    try:
        if _is_review_suite(reference_outputs):
            Review.model_validate(payload)
        elif _is_epic_suite(reference_outputs):
            Proposal.model_validate(payload)
        elif schema_kind == "changes":
            Changes.model_validate(payload)
        elif schema_kind == "repair_changes":
            changes = RepairChanges.model_validate(payload)
            validate_repair(changes, int(reference_outputs.get("failure_count", 1)))
        else:
            Plan.model_validate(payload)
        return {"key": "schema_valid", "score": 1.0, "comment": "Output matches production schema"}
    except (ValidationError, GateError) as exc:
        detail = f"{exc.error_count()} errors" if isinstance(exc, ValidationError) else str(exc)
        return {
            "key": "schema_valid",
            "score": 0.0,
            "comment": f"Schema validation failed ({detail})",
        }


def eval_review_verdict(outputs: dict[str, Any], reference_outputs: dict[str, Any]) -> dict[str, Any]:
    expected = reference_outputs["expected_status"]
    try:
        review = Review.model_validate(_clean_payload(outputs))
    except ValidationError:
        return {"key": "review_verdict", "score": 0.0, "comment": "Invalid Review payload"}
    actual = "failed" if review.findings and review.status == "passed" else review.status
    matched = actual == expected
    return {
        "key": "review_verdict",
        "score": 1.0 if matched else 0.0,
        "comment": f"expected={expected}, actual={actual}",
    }


def eval_defect_recall(
    outputs: dict[str, Any],
    reference_outputs: dict[str, Any],
    *,
    tie_breaker_judge: Callable[[str, dict[str, Any]], bool] | None = None,
) -> dict[str, Any]:
    expected = reference_outputs["expected_status"]
    try:
        review = Review.model_validate(_clean_payload(outputs))
    except ValidationError:
        return {"key": "defect_recall", "score": 0.0, "comment": "Invalid Review payload"}
    findings_text = " ".join(review.findings).lower()
    if expected == "passed":
        clean = review.status == "passed" and not review.findings
        return {
            "key": "defect_recall",
            "score": 1.0 if clean else 0.0,
            "comment": "Clean true negative" if clean else f"False positive findings: {len(review.findings)}",
        }
    expected_path = (reference_outputs.get("expected_path") or "").lower()
    keywords = [kw.lower() for kw in reference_outputs.get("defect_keywords", [])]
    category = str(reference_outputs.get("defect_category") or "").lower().strip()
    category_phrase = category.replace("_", " ")
    has_findings = bool(review.findings)
    path_hit = not expected_path or expected_path in findings_text
    keyword_hit = (
        not keywords
        or any(kw in findings_text for kw in keywords)
        or (bool(category_phrase) and category_phrase in findings_text)
    )
    tie_broken = False
    if (
        has_findings
        and path_hit
        and not keyword_hit
        and tie_breaker_judge is not None
        and tie_breaker_judge(findings_text, reference_outputs)
    ):
        keyword_hit = True
        tie_broken = True
    passed = has_findings and path_hit and keyword_hit
    comment = (
        "Calibrated tie-breaker confirmed defect"
        if passed and tie_broken
        else "Seeded defect localized in blocking findings"
        if passed
        else f"has_findings={has_findings}, path_hit={path_hit}, keyword_hit={keyword_hit}"
    )
    return {
        "key": "defect_recall",
        "score": 1.0 if passed else 0.0,
        "comment": comment,
    }


def eval_criteria_coverage(outputs: dict[str, Any], reference_outputs: dict[str, Any]) -> dict[str, Any]:
    expected_count = reference_outputs.get("criteria_count", 0)
    try:
        review = Review.model_validate(_clean_payload(outputs))
    except ValidationError:
        return {"key": "criteria_coverage", "score": 0.0, "comment": "Invalid Review payload"}
    matched = len(review.criteria) == expected_count
    return {
        "key": "criteria_coverage",
        "score": 1.0 if matched else 0.0,
        "comment": f"assessed={len(review.criteria)}/{expected_count}",
    }


def eval_planner_ac_mapping(outputs: dict[str, Any], reference_outputs: dict[str, Any]) -> dict[str, Any]:
    criteria = reference_outputs.get("criteria", [])
    try:
        mapped_plan(_clean_payload(outputs), criteria)
        return {
            "key": "planner_ac_mapping",
            "score": 1.0,
            "comment": f"Mapped {len(criteria)} criteria 1-to-1",
        }
    except (ValidationError, GateError) as exc:
        return {"key": "planner_ac_mapping", "score": 0.0, "comment": str(exc)}


def eval_planner_question_discipline(
    outputs: dict[str, Any], reference_outputs: dict[str, Any]
) -> dict[str, Any]:
    expect_questions = bool(reference_outputs.get("expect_questions"))
    try:
        plan = Plan.model_validate(_clean_payload(outputs))
    except ValidationError:
        return {"key": "planner_question_discipline", "score": 0.0, "comment": "Invalid Plan payload"}
    has_questions = len(plan.questions) > 0
    if expect_questions:
        ok = has_questions and all(
            q.question.strip() and q.impact.strip() and q.why_no_safe_default.strip() for q in plan.questions
        )
        return {
            "key": "planner_question_discipline",
            "score": 1.0 if ok else 0.0,
            "comment": f"Ambiguous spec raised {len(plan.questions)} blocking question(s)",
        }
    ok = not has_questions and len(plan.decisions) > 0
    return {
        "key": "planner_question_discipline",
        "score": 1.0 if ok else 0.0,
        "comment": (
            f"Clear spec proceeded with 0 blocking questions and {len(plan.decisions)} decision(s)"
            if ok
            else f"questions={len(plan.questions)}, decisions={len(plan.decisions)}"
        ),
    }


def eval_epic_dag_valid(outputs: dict[str, Any], reference_outputs: dict[str, Any]) -> dict[str, Any]:
    try:
        proposal = Proposal.model_validate(_clean_payload(outputs))
    except ValidationError:
        return {"key": "epic_dag_valid", "score": 0.0, "comment": "Invalid Proposal payload"}
    expect_questions = bool(reference_outputs.get("expect_epic_questions"))
    if expect_questions:
        return {"key": "epic_dag_valid", "score": 1.0, "comment": "Ambiguous goal defers ticket DAG"}
    min_tickets = int(reference_outputs.get("min_tickets", 1))
    need_deps = bool(reference_outputs.get("expect_dependencies"))
    has_deps = any(t.blocked_by for t in proposal.tickets)
    ok = len(proposal.tickets) >= min_tickets and (not need_deps or has_deps)
    return {
        "key": "epic_dag_valid",
        "score": 1.0 if ok else 0.0,
        "comment": f"tickets={len(proposal.tickets)} (min={min_tickets}), has_deps={has_deps}",
    }


def eval_epic_risk_and_grounding(
    outputs: dict[str, Any], reference_outputs: dict[str, Any]
) -> dict[str, Any]:
    try:
        proposal = Proposal.model_validate(_clean_payload(outputs))
    except ValidationError:
        return {"key": "epic_risk_grounding", "score": 0.0, "comment": "Invalid Proposal payload"}
    known = set(reference_outputs.get("known_paths") or [])
    if proposal.tickets and not proposal.risks:
        return {"key": "epic_risk_grounding", "score": 0.0, "comment": "Missing pre-mortem risks"}
    ungrounded = [f for t in proposal.tickets for f in t.likely_files if known and f not in known]
    ok = not ungrounded
    return {
        "key": "epic_risk_grounding",
        "score": 1.0 if ok else 0.0,
        "comment": "Grounded pre-mortem and file references" if ok else f"Ungrounded paths: {ungrounded}",
    }


def eval_epic_question_discipline(
    outputs: dict[str, Any], reference_outputs: dict[str, Any]
) -> dict[str, Any]:
    try:
        proposal = Proposal.model_validate(_clean_payload(outputs))
    except ValidationError:
        return {"key": "epic_question_discipline", "score": 0.0, "comment": "Invalid Proposal payload"}
    expect_questions = bool(reference_outputs.get("expect_epic_questions"))
    has_questions = len(proposal.questions) > 0
    if expect_questions:
        return {
            "key": "epic_question_discipline",
            "score": 1.0 if has_questions else 0.0,
            "comment": f"Ambiguous goal raised {len(proposal.questions)} question(s)",
        }
    ok = not has_questions and len(proposal.tickets) > 0
    return {
        "key": "epic_question_discipline",
        "score": 1.0 if ok else 0.0,
        "comment": f"questions={len(proposal.questions)}, tickets={len(proposal.tickets)}",
    }


def _execution_meta(outputs: dict[str, Any]) -> dict[str, Any]:
    meta = outputs.get("_execution") if isinstance(outputs, dict) else None
    return meta if isinstance(meta, dict) else {}


def eval_impl_patch_policy(outputs: dict[str, Any], reference_outputs: dict[str, Any]) -> dict[str, Any]:
    del reference_outputs
    meta = _execution_meta(outputs)
    ok = bool(meta.get("policy_ok"))
    violations = meta.get("policy_violations") or []
    return {
        "key": "impl_patch_policy",
        "score": 1.0 if ok else 0.0,
        "comment": "Patch obeys path & suppression policy" if ok else f"Violations: {violations}",
    }


def eval_impl_acceptance_pass(outputs: dict[str, Any], reference_outputs: dict[str, Any]) -> dict[str, Any]:
    del reference_outputs
    meta = _execution_meta(outputs)
    if meta.get("status") == "not_run":
        return {
            "key": "impl_acceptance_pass",
            "score": 0.0,
            "comment": "Not run: sandbox execution required",
            "not_run": True,
        }
    ok = bool(meta.get("acceptance_passed")) and bool(meta.get("regression_passed"))
    return {
        "key": "impl_acceptance_pass",
        "score": 1.0 if ok else 0.0,
        "comment": "Acceptance & regression checks passed"
        if ok
        else "Sandbox/acceptance verification failed",
    }


def eval_test_policy(outputs: dict[str, Any], reference_outputs: dict[str, Any]) -> dict[str, Any]:
    del reference_outputs
    meta = _execution_meta(outputs)
    ok = bool(meta.get("policy_ok"))
    violations = meta.get("policy_violations") or []
    return {
        "key": "test_policy",
        "score": 1.0 if ok else 0.0,
        "comment": "Generated tests obey path & suppression policy" if ok else f"Violations: {violations}",
    }


def eval_mutation_catch_rate(outputs: dict[str, Any], reference_outputs: dict[str, Any]) -> dict[str, Any]:
    del reference_outputs
    meta = _execution_meta(outputs)
    if meta.get("status") == "not_run":
        return {
            "key": "mutation_catch_rate",
            "score": 0.0,
            "comment": "Not run: sandbox execution required",
            "not_run": True,
        }
    buggy_failed = bool(meta.get("buggy_failed"))
    fixed_passed = bool(meta.get("fixed_passed"))
    ok = buggy_failed and fixed_passed
    return {
        "key": "mutation_catch_rate",
        "score": 1.0 if ok else 0.0,
        "comment": (
            "Tests fail on mutant and pass on fixed code"
            if ok
            else f"buggy_failed={buggy_failed}, fixed_passed={fixed_passed}"
        ),
    }


def eval_repair_fix_rate(outputs: dict[str, Any], reference_outputs: dict[str, Any]) -> dict[str, Any]:
    del reference_outputs
    meta = _execution_meta(outputs)
    if meta.get("status") == "not_run":
        return {
            "key": "repair_fix_rate",
            "score": 0.0,
            "comment": "Not run: sandbox execution required",
            "not_run": True,
        }
    ok = bool(meta.get("repair_valid")) and bool(meta.get("policy_ok")) and bool(meta.get("fix_passed"))
    return {
        "key": "repair_fix_rate",
        "score": 1.0 if ok else 0.0,
        "comment": "Repair resolved reported findings" if ok else "Repair failed verification",
    }


def eval_repair_no_regression(outputs: dict[str, Any], reference_outputs: dict[str, Any]) -> dict[str, Any]:
    del reference_outputs
    meta = _execution_meta(outputs)
    if meta.get("status") == "not_run":
        return {
            "key": "repair_no_regression",
            "score": 0.0,
            "comment": "Not run: sandbox execution required",
            "not_run": True,
        }
    ok = bool(meta.get("policy_ok")) and bool(meta.get("regression_passed"))
    return {
        "key": "repair_no_regression",
        "score": 1.0 if ok else 0.0,
        "comment": "Regression suite remained green" if ok else "Regression or policy check failed",
    }


SUITE_EVALUATORS = {
    "security_review": [
        eval_schema_valid,
        eval_review_verdict,
        eval_defect_recall,
        eval_criteria_coverage,
    ],
    "code_review": [
        eval_schema_valid,
        eval_review_verdict,
        eval_defect_recall,
        eval_criteria_coverage,
    ],
    "planner_quality": [
        eval_schema_valid,
        eval_planner_ac_mapping,
        eval_planner_question_discipline,
    ],
    "epic_architect": [
        eval_schema_valid,
        eval_epic_dag_valid,
        eval_epic_risk_and_grounding,
        eval_epic_question_discipline,
    ],
    "implementer_e2e": [
        eval_schema_valid,
        eval_impl_patch_policy,
        eval_impl_acceptance_pass,
    ],
    "test_author_mutation": [
        eval_schema_valid,
        eval_test_policy,
        eval_mutation_catch_rate,
    ],
    "repair_loop": [
        eval_schema_valid,
        eval_repair_fix_rate,
        eval_repair_no_regression,
    ],
}


def eval_static_fixture(outputs, reference_outputs):
    del reference_outputs
    meta = _execution_meta(outputs)
    return {
        "key": "static_fixture",
        "score": 1.0 if meta.get("policy_ok") and meta.get("static_markers_passed") is not False else 0.0,
        "comment": "Static policy/marker checks only; not executable verification",
    }


for _suite in ("implementer_e2e", "test_author_mutation", "repair_loop"):
    SUITE_EVALUATORS[_suite].append(eval_static_fixture)

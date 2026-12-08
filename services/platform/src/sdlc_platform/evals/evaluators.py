"""Deterministic evaluators for review and planning quality benchmarks."""

from __future__ import annotations

from typing import Any

from pydantic import ValidationError

from ..live.policy import GateError, Plan, Review, mapped_plan


def _is_review_suite(reference_outputs: dict[str, Any]) -> bool:
    return "expected_status" in reference_outputs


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
    try:
        if _is_review_suite(reference_outputs):
            Review.model_validate(outputs)
        else:
            Plan.model_validate(outputs)
        return {"key": "schema_valid", "score": 1.0, "comment": "Output matches production schema"}
    except ValidationError as exc:
        return {
            "key": "schema_valid",
            "score": 0.0,
            "comment": f"Schema validation failed ({exc.error_count()} errors)",
        }


def eval_review_verdict(outputs: dict[str, Any], reference_outputs: dict[str, Any]) -> dict[str, Any]:
    expected = reference_outputs["expected_status"]
    try:
        review = Review.model_validate(outputs)
    except ValidationError:
        return {"key": "review_verdict", "score": 0.0, "comment": "Invalid Review payload"}
    actual = "failed" if review.findings and review.status == "passed" else review.status
    matched = actual == expected
    return {
        "key": "review_verdict",
        "score": 1.0 if matched else 0.0,
        "comment": f"expected={expected}, actual={actual}",
    }


def eval_defect_recall(outputs: dict[str, Any], reference_outputs: dict[str, Any]) -> dict[str, Any]:
    expected = reference_outputs["expected_status"]
    try:
        review = Review.model_validate(outputs)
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
    has_findings = bool(review.findings)
    path_hit = not expected_path or expected_path in findings_text
    keyword_hit = not keywords or any(kw in findings_text for kw in keywords)
    passed = has_findings and path_hit and keyword_hit
    return {
        "key": "defect_recall",
        "score": 1.0 if passed else 0.0,
        "comment": (
            "Seeded defect localized in blocking findings"
            if passed
            else f"has_findings={has_findings}, path_hit={path_hit}, keyword_hit={keyword_hit}"
        ),
    }


def eval_criteria_coverage(outputs: dict[str, Any], reference_outputs: dict[str, Any]) -> dict[str, Any]:
    expected_count = reference_outputs.get("criteria_count", 0)
    try:
        review = Review.model_validate(outputs)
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
        mapped_plan(outputs, criteria)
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
        plan = Plan.model_validate(outputs)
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
}

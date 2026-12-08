from copy import deepcopy

import pytest
from pydantic import ValidationError
from sdlc_platform.live.policy import GateError, mapped_plan


def response():
    return {
        "steps": ["Implement and test"],
        "risks": [],
        "questions": [],
        "acceptance_tests": [
            {"criterion_id": "AC-2", "tests": ["Reject null", "Reject blank", "Reject invalid type"]},
            {"criterion_id": "AC-1", "tests": ["Create task", "Verify UUID"]},
        ],
    }


def test_multiple_tests_per_criterion_are_valid_and_ordered_by_id():
    result = mapped_plan(response(), ["Create a task", "Reject invalid input"])
    assert result["acceptance_tests"] == [
        "Create task; Verify UUID",
        "Reject null; Reject blank; Reject invalid type",
    ]
    assert [x["criterion_id"] for x in result["acceptance_mapping"]] == ["AC-1", "AC-2"]


@pytest.mark.parametrize("ids", [["AC-1"], ["AC-1", "AC-1"], ["AC-1", "AC-3"], ["AC-1", "AC-2", "AC-3"]])
def test_missing_duplicate_and_unknown_criteria_still_block(ids):
    value = response()
    value["acceptance_tests"] = [{"criterion_id": key, "tests": ["Verify behavior"]} for key in ids]
    with pytest.raises(GateError):
        mapped_plan(value, ["Create a task", "Reject invalid input"])


@pytest.mark.parametrize("tests", [[], [""], ["   "], ["Valid", "   "]])
def test_empty_test_groups_and_blank_descriptions_block(tests):
    value = deepcopy(response())
    value["acceptance_tests"][0]["tests"] = tests
    with pytest.raises(ValidationError):
        mapped_plan(value, ["Create a task", "Reject invalid input"])


def test_flat_output_is_not_silently_reassigned_to_criteria():
    value = response()
    value["acceptance_tests"] = ["Create task", "Reject invalid input"]
    with pytest.raises(ValidationError):
        mapped_plan(value, ["Create a task", "Reject invalid input"])


def test_reversible_decisions_do_not_become_blocking_questions():
    value = response()
    value["decisions"] = ["Use FastAPI error conventions; do not add rate limiting."]
    result = mapped_plan(value, ["Create a task", "Reject invalid input"])
    assert result["questions"] == []
    assert result["decisions"] == value["decisions"]


def test_genuine_blocker_retains_impact_and_reason_for_human_resolution():
    value = response()
    value["questions"] = [
        {
            "question": "Should task creation be public or authenticated?",
            "impact": "The ticket requires both public access and authenticated access.",
            "why_no_safe_default": "Either implementation contradicts an explicit requirement.",
        }
    ]
    result = mapped_plan(value, ["Create a task", "Reject invalid input"])
    assert len(result["questions"]) == 1
    assert "contradicts an explicit requirement" in result["questions"][0]
    assert "Impact:" in result["questions"][0]


@pytest.mark.parametrize(
    "question",
    [
        "Any preferred documentation wording?",
        {"question": "Any preferred documentation wording?"},
        {"question": "Any preference?", "impact": "", "why_no_safe_default": ""},
    ],
)
def test_unsupported_questions_are_rejected_not_silently_approved(question):
    value = response()
    value["questions"] = [question]
    with pytest.raises(ValidationError):
        mapped_plan(value, ["Create a task", "Reject invalid input"])

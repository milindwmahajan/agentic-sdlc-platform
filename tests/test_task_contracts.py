import pytest
from sdlc_platform.domain import digest
from sdlc_platform.live import activities
from sdlc_platform.live.policy import GateError
from sdlc_platform.live.task_contracts import (
    CREATE_TASK,
    CREATE_TASK_CRITERIA,
    GENERIC,
    approval_digest,
    contract_for,
    select_contract,
)


def test_exact_original_criteria_keep_trusted_contract():
    assert select_contract(CREATE_TASK_CRITERIA) == CREATE_TASK
    assert select_contract(["Add GET /version"]) == GENERIC
    assert select_contract([*CREATE_TASK_CRITERIA[:-1], "Different documentation behavior"]) == GENERIC
    assert contract_for({}) == CREATE_TASK  # Preserve recorded histories.
    with pytest.raises(GateError):
        contract_for({"task_contract": "invented"})


def test_approval_binds_contract_and_preserves_historical_digest():
    context = {
        k: {}
        for k in ("requirement", "criteria", "base", "plan", "profile", "image", "model_config", "discussion")
    }
    assert approval_digest(context) == digest(context)
    original = approval_digest({**context, "task_contract": CREATE_TASK})
    assert original != approval_digest({**context, "task_contract": GENERIC})
    assert original != approval_digest(context)


def test_generic_context_does_not_disclose_unrelated_feature_rules(monkeypatch):
    monkeypatch.setattr(activities, "validate_run_configuration", lambda _: None)
    context = {
        "model_config": {},
        "requirement": "Add GET /version",
        "criteria": ["Return version"],
        "files": {},
        "base": {"sha": "base"},
        "task_contract": GENERIC,
    }
    generic = activities.model_context(context)
    assert "trusted_documentation_contract" not in generic
    assert "response_contract_guidance" not in generic
    assert "verification_guidance" not in generic
    legacy = activities.model_context({**context, "task_contract": CREATE_TASK})
    assert "test_task_openapi_contract" in legacy["trusted_documentation_contract"]

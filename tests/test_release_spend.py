import pytest
from sdlc_platform.live.policy import GateError
from sdlc_platform.live.spending import reservation


def test_frozen_planner_budget():
    choice = {"provider": "openai", "model": "gpt-5.4-2026-03-05"}
    config = {"max_context_bytes": 180000, "max_output_tokens": 24000, "roles": {"planner": choice}}
    profile = {"run_budget_cents": 2000}
    assert reservation(profile, config)["required_cents"] == 161
    assert choice["model"] == "gpt-5.4-2026-03-05"
    for model in ("gpt-5.4-2099-01-01", "gpt-5.4-fictional"):
        choice["model"] = model
        with pytest.raises(GateError, match="priced"):
            reservation(profile, config)

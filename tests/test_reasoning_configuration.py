import pytest
from sdlc_platform.live import models
from sdlc_platform.live.policy import GateError


def test_reasoning_setting_is_approval_bound(monkeypatch):
    monkeypatch.setenv("LIVE_MODEL_PROVIDER", "openai")
    monkeypatch.setenv("LIVE_MODEL", "gpt-5.4-2026-03-05")
    before = models.configuration()
    monkeypatch.setenv("LIVE_TEST_AUTHOR_REASONING_EFFORT", "medium")
    after = models.configuration()
    assert before != after
    assert after["roles"]["test_author"]["reasoning_effort"] == "medium"
    monkeypatch.setenv("LIVE_TEST_AUTHOR_REASONING_EFFORT", "unsupported")
    with pytest.raises(GateError):
        models.configuration()


def test_openai_wire_receives_explicit_effort(monkeypatch):
    captured = []

    def post(url, headers, body):
        captured.append(body)
        return {"model": "example", "choices": [{"finish_reason": "stop", "message": {"content": "{}"}}]}

    monkeypatch.setattr(models, "post", post)
    provider = models.OpenAIProvider()
    provider.generate(models.ModelRequest("example", "system", "{}", 12000, "medium"), "fake")
    assert captured[-1]["reasoning_effort"] == "medium"
    provider.generate(models.ModelRequest("example", "system", "{}", 12000), "fake")
    assert "reasoning_effort" not in captured[-1]

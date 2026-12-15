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


@pytest.fixture
def capped(monkeypatch):
    import os
    from datetime import datetime
    from unittest.mock import Mock

    from sdlc_platform.live import ledger
    from sdlc_platform.live.models import ModelRequest
    from sdlc_platform.storage import connection, migrate

    url = os.environ.get("TICKET_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Disposable PostgreSQL required")
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("SDLC_BUDGET_CENTS", "40")
    monkeypatch.setattr(ledger, "datetime", Mock(now=lambda tz: datetime(2026, 12, 15, tzinfo=tz)))
    migrate()
    with connection() as db:
        assert db.execute("SELECT 1 FROM schema_versions WHERE version=20").fetchone()
        db.execute("TRUNCATE model_spend")
    return ModelRequest("gpt-5.4-2026-03-05", "test", "example", 100)


def test_concurrent_reservations_and_replay(capped):
    from concurrent.futures import ThreadPoolExecutor

    from sdlc_platform.live import ledger
    from sdlc_platform.live.models import ModelResponse
    from sdlc_platform.live.policy import LocalModelBlock

    def dispatch(key):
        try:
            return ledger.reserve("openai", capped, "planner", {"job": key})
        except LocalModelBlock:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(dispatch, ["first", "second"]))
    assert results.count(None) == 1
    op = next(x for x in results if x)
    assert ledger.status()["pending"] == 1
    with pytest.raises(GateError, match="Prior model"):
        dispatch(op)
    usage = {"input_tokens": 100, "output_tokens": 10, "total_tokens": 110}
    result = ModelResponse({}, capped.model, None, usage)
    ledger.settle(op, "openai", capped.model, result)
    ledger.settle(op, "openai", capped.model, result)
    assert ledger.status()["settled"] == 400
    assert ledger.status()["pending"] == 0
    assert dispatch("third") == "third"
    ledger.settle("third", "openai", capped.model, ModelResponse({}, "unknown", None, {}))
    assert ledger.status()["disputes"] == 1
    assert dispatch("fourth") is None


def test_scope_and_configuration(capped, monkeypatch):
    from datetime import datetime
    from types import SimpleNamespace
    from unittest.mock import Mock

    from sdlc_platform import embeddings
    from sdlc_platform.live import ledger
    from sdlc_platform.live.models import ModelResponse
    from sdlc_platform.live.probe_activities import live_probe_model_json
    from sdlc_platform.storage import connection

    def reserve(**kw):
        return ledger.reserve("openai", capped, "planner", kw)

    monkeypatch.setenv("SDLC_BUDGET_CENTS", "bad")
    with pytest.raises(GateError, match="Invalid cumulative"):
        ledger.status()
    monkeypatch.setenv("SDLC_BUDGET_CENTS", "2000")
    monkeypatch.setenv("SDLC_EPIC_BUDGET_CENTS", "40")
    monkeypatch.setenv("SDLC_PROJECT_BUDGET_CENTS", "70")
    assert embeddings.cached_vectors(["no cost"]) is None
    monkeypatch.setenv("LIVE_OPENAI_API_KEY", "dummy")
    assert (
        "disabled"
        in live_probe_model_json({"confirmed": True, "provider": "openai", "model": capped.model})["error"]
    )
    with pytest.raises(GateError, match="durable"):
        reserve()
    with pytest.raises(GateError, match="approved direct"):
        ledger.ceiling("custom", capped)
    with pytest.raises(GateError, match="resolve"):
        reserve(job="job", item="absent")
    with connection() as db:
        db.execute("""INSERT INTO backlog_items VALUES ('spend-test','{"epic_id":"e"}')""")
    try:
        assert reserve(job="job", item="spend-test", repository="a") == "job"
    finally:
        with connection() as db:
            db.execute("DELETE FROM backlog_items WHERE id='spend-test'")
    with pytest.raises(GateError, match="epic budget"):
        reserve(job="two", epic="e", repository="a")
    ledger.settle("job", "openai", capped.model, ModelResponse({}, capped.model, None, {}))
    assert ledger.status()["pending"] == 1
    reserve(job="two", repository="a")
    reserve(job="three", repository="a")
    with pytest.raises(GateError, match="repository budget"):
        reserve(job="four", repository="a")
    monkeypatch.setattr(ledger.activity, "in_activity", lambda: True)
    monkeypatch.setattr(
        ledger.activity,
        "info",
        lambda: SimpleNamespace(workflow_id="wf", workflow_run_id="run", activity_id="id"),
    )
    assert reserve(repository="b")
    assert ledger.ceiling("openai", type(capped)(capped.model, "a" * 210000, "x", 1)) > 1000000
    monkeypatch.setattr(ledger, "datetime", Mock(now=lambda tz: datetime(2028, 1, 1, tzinfo=tz)))
    with pytest.raises(GateError, match="expired"):
        reserve()


def test_dispatch_charges_rejected_output_and_holds_timeouts(capped, monkeypatch):
    import asyncio

    import httpx
    from sdlc_platform import api
    from sdlc_platform.live import ledger, models

    monkeypatch.setenv("SDLC_MODE", "hybrid")
    monkeypatch.setenv("LIVE_OPENAI_API_KEY", "dummy")
    monkeypatch.setattr(api, "runner_health", lambda: {"ready": True})
    monkeypatch.setattr(
        models,
        "configuration",
        lambda: {
            "roles": {"planner": {"provider": "openai", "model": capped.model}},
            "max_context_bytes": 180000,
            "max_output_tokens": 100,
            "prompt_version": "test",
        },
    )
    sent = []

    def reply(url, headers, body):
        sent.append(body)
        assert "_billing_scope" not in str(body)
        assert ledger.status()["pending"] == 1
        if len(sent) == 2:
            raise httpx.ReadTimeout("uncertain")
        return {
            "model": capped.model,
            "usage": {"prompt_tokens": 100, "completion_tokens": 10, "total_tokens": 110},
            "choices": [{"finish_reason": "length"}],
        }

    monkeypatch.setattr(models, "post", reply)

    def run(job):
        models.Model().complete("planner", "test", {"_billing_scope": {"job": job}})

    with pytest.raises(models.InvalidProviderOutput):
        run("rejected")
    assert ledger.status()["settled"] == 400
    with pytest.raises(GateError, match="transport"):
        run("lost")
    with pytest.raises(GateError, match="Prior model"):
        run("lost")
    with pytest.raises(GateError, match="Insufficient"):
        run("another")
    assert len(sent) == 2
    monkeypatch.setenv("SDLC_BUDGET_CENTS", "0")
    assert not asyncio.run(api.live_status())["ready"]

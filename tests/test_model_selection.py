import json
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from sdlc_platform import api
from sdlc_platform.domain import digest
from sdlc_platform.live import catalog, models
from sdlc_platform.live.policy import GateError


@pytest.fixture
def configured(monkeypatch, tmp_path):
    for role in models.ROLES:
        for suffix in ("MODEL", "PROVIDER", "REASONING_EFFORT"):
            monkeypatch.delenv(f"LIVE_{role.upper()}_{suffix}", raising=False)
    monkeypatch.setenv("LIVE_MODEL", "model-a")
    monkeypatch.setenv("LIVE_MODEL_PROVIDER", "openai")
    monkeypatch.setenv("LIVE_OPENAI_API_KEY", "fake-openai-key")
    monkeypatch.delenv("LIVE_ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("SDLC_PROVIDERS_ENV_FILE", str(tmp_path / "missing-providers.env"))
    path = tmp_path / "models.json"
    path.write_text(
        json.dumps(
            [
                {"provider": "openai", "model": "model-a"},
                {"provider": "openai", "model": "model-b"},
                {"provider": "anthropic", "model": "claude-example"},
            ]
        )
    )
    monkeypatch.setenv("LIVE_MODEL_CATALOG", str(path))
    c = catalog.model_catalog()
    return c, catalog.resolve_selection(c["defaults"], c, models.configuration())


def test_defaults_can_change_without_switching_an_existing_run(configured, monkeypatch):
    _, frozen = configured
    before = json.dumps(frozen, sort_keys=True)
    monkeypatch.setenv("LIVE_MODEL", "model-b")
    catalog.validate_run_configuration(frozen)
    seen = []

    class Provider:
        def generate(self, request, key):
            assert key == "fake-openai-key"
            seen.append(request)
            return models.ModelResponse({}, request.model, "response", {})

    monkeypatch.setitem(models.PROVIDERS, "openai", Provider())
    models.Model().complete("implementer", "Return JSON", {"_model_config": frozen, "source": "example"})
    assert seen[0].model == "model-a"
    assert "_model_config" not in seen[0].user
    assert json.dumps(frozen, sort_keys=True) == before


def test_catalog_refuses_missing_keys_unapproved_ids_and_missing_roles(configured):
    c, _ = configured
    unavailable = next(o["id"] for o in c["options"] if o["provider"] == "anthropic")
    for selection in [
        {},
        {**c["defaults"], "security_review": "invented"},
        {**c["defaults"], "security_review": unavailable},
    ]:
        with pytest.raises(GateError):
            catalog.resolve_selection(selection, c, models.configuration())
    assert "fake-openai-key" not in json.dumps(c)


def test_changed_policy_or_revoked_model_blocks_frozen_run(configured, monkeypatch, tmp_path):
    _, frozen = configured
    frozen["max_calls"] = 100
    with pytest.raises(GateError):
        catalog.validate_run_configuration(frozen)
    frozen["max_calls"] = models.configuration()["max_calls"]
    monkeypatch.setenv("LIVE_MODEL", "model-b")
    path = tmp_path / "revoked.json"
    path.write_text("[]")
    monkeypatch.setenv("LIVE_MODEL_CATALOG", str(path))
    with pytest.raises(GateError):
        catalog.validate_run_configuration(frozen)


def test_metadata_probe_deduplicates_models_and_rejects_failure_without_generation(configured, monkeypatch):
    _, frozen = configured
    actual_client = httpx.Client
    requests = []

    def handler(request):
        requests.append(request)
        assert request.method == "GET" and not request.content
        return httpx.Response(403, json={"error": "private provider text"})

    monkeypatch.setattr(
        httpx, "Client", lambda **kwargs: actual_client(transport=httpx.MockTransport(handler), **kwargs)
    )
    with pytest.raises(GateError, match="HTTP 403") as error:
        catalog.validate_model_access(frozen)
    assert "private provider text" not in str(error.value)
    assert len(requests) == 1


def test_create_snapshots_selection_and_preserves_original_idempotency_digest(
    configured, monkeypatch, direct_dispatch_stub
):
    c, _ = configured
    state = {"ready": True, "model_catalog": c, "model_config": models.configuration()}

    async def status():
        return state

    monkeypatch.setattr(api, "live_status", status)
    monkeypatch.setattr(api, "get_snapshot", lambda _: None)
    monkeypatch.setattr(api, "get_model_profile", lambda: {"revision": 1, "selection": c["defaults"]})
    sent = []

    async def start(*args, **kwargs):
        sent.append(args[1])

    api.app.state.temporal = SimpleNamespace(start_workflow=start)
    body = {
        "title": "Test model profile",
        "requirement": "Implement the required behavior",
        "criteria": ["Expected behavior"],
        "issue_number": None,
        "model_selection": c["defaults"],
    }
    client = TestClient(api.app)
    headers = {
        "Origin": "http://127.0.0.1:4180",
        "X-SDLC-Client": "local-demo",
        "Idempotency-Key": str(uuid4()),
    }
    with monkeypatch.context() as bounded:
        bounded.setattr(api, "require_ready", lambda: {"repository": "test/budget", "run_budget_cents": 100})
        rejected = client.post("/v1/live/runs", json=body, headers=headers)
        assert rejected.status_code == 422 and "priced model" in rejected.text
        assert not sent
    response = client.post("/v1/live/runs", json=body, headers=headers)
    assert response.status_code == 202, response.text
    assert sent[0]["_request_digest"] == digest(body)
    assert sent[0]["_model_config"]["roles"]["planner"]["model"] == "model-a"
    assert sent[0]["_model_config"]["selection_version"] == 1
    body["model_selection"] = {**c["defaults"], "planner": "unknown"}
    assert client.post("/v1/live/runs", json=body, headers=headers).status_code == 409
    assert len(sent) == 1


def test_profile_save_conflict_is_not_silently_overwritten(configured, monkeypatch):
    c, _ = configured

    async def status():
        return {"ready": True, "model_catalog": c, "model_config": models.configuration()}

    monkeypatch.setattr(api, "live_status", status)
    monkeypatch.setattr(api, "save_model_profile", lambda *_: None)
    client = TestClient(api.app)
    headers = {"Origin": "http://127.0.0.1:4180", "X-SDLC-Client": "local-demo"}
    response = client.post(
        "/v1/model-profile", json={"selection": c["defaults"], "expected_revision": 0}, headers=headers
    )
    assert response.status_code == 409
    assert (
        client.post(
            "/v1/model-profile", json={"selection": c["defaults"], "expected_revision": 0}
        ).status_code
        == 403
    )


@pytest.mark.parametrize(
    "entry",
    [
        {"provider": [], "model": "model-a"},
        {"provider": "openai", "model": {}},
        {"provider": "openai", "model": " model-a"},
        *(
            {"provider": "openai", "model": "model-a", "reasoning_effort": value}
            for value in ([], {}, None, False, "")
        ),
    ],
)
def test_malformed_catalog_reports_configuration_error(configured, monkeypatch, tmp_path, entry):
    from sdlc_platform.live import worker

    path = tmp_path / "invalid.json"
    path.write_text(json.dumps([entry]))
    monkeypatch.setenv("LIVE_MODEL_CATALOG", str(path))
    monkeypatch.setenv("LIVE_GITHUB_TOKEN", "fake-token")
    monkeypatch.setenv("LIVE_SANDBOX_IMAGE", "fake-image")
    result = worker.readiness()
    assert result["ready"] is False
    assert "catalog" in result["reason"]
    assert "fake-token" not in json.dumps(result)


def test_each_role_routes_to_frozen_provider_with_its_own_credential(configured, monkeypatch):
    monkeypatch.setenv("LIVE_ANTHROPIC_API_KEY", "fake-anthropic-key")
    c = catalog.model_catalog()
    selected = dict(c["defaults"])
    selected["security_review"] = next(o["id"] for o in c["options"] if o["provider"] == "anthropic")
    frozen = catalog.resolve_selection(selected, c, models.configuration())
    seen = []

    class Provider:
        def __init__(self, name):
            self.name = name

        def generate(self, request, key):
            assert key == f"fake-{self.name}-key"
            assert "_model_config" not in request.user
            seen.append((self.name, request.model))
            return models.ModelResponse({}, request.model, "response", {})

    for name in ("openai", "anthropic"):
        monkeypatch.setitem(models.PROVIDERS, name, Provider(name))
    for role in models.ROLES:
        _, usage = models.Model().complete(role, "Return JSON", {"_model_config": frozen})
        assert usage["provider"] == frozen["roles"][role]["provider"]
        assert usage["configured_model"] == frozen["roles"][role]["model"]
    assert seen == [(frozen["roles"][r]["provider"], frozen["roles"][r]["model"]) for r in models.ROLES]


def test_intake_freezes_repository_merge_policy_and_manual_override(
    configured, monkeypatch, direct_dispatch_stub
):
    c, _ = configured

    async def status():
        return {"ready": True, "model_catalog": c, "model_config": models.configuration()}

    monkeypatch.setattr(api, "live_status", status)
    monkeypatch.setattr(api, "get_snapshot", lambda _: None)
    monkeypatch.setattr(api, "get_model_profile", lambda: {"revision": 0, "selection": c["defaults"]})
    monkeypatch.setattr(api, "get_merge_policy", lambda: {"revision": 4, "mode": "automatic"})
    sent = []

    async def start(*args, **kwargs):
        sent.append(args[1])

    api.app.state.temporal = SimpleNamespace(start_workflow=start)
    client = TestClient(api.app)
    body = {
        "title": "New behavior",
        "requirement": "Implement a scoped change",
        "criteria": ["Expected behavior"],
    }
    for mode, expected in [("repository_default", "automatic"), ("manual", "manual")]:
        headers = {
            "Origin": "http://127.0.0.1:4180",
            "X-SDLC-Client": "local-demo",
            "Idempotency-Key": str(uuid4()),
        }
        response = client.post("/v1/live/runs", json={**body, "merge_mode": mode}, headers=headers)
        assert response.status_code == 202, response.text
        assert sent[-1]["_merge_policy"] == {"revision": 4, "mode": expected}
    assert (
        client.post("/v1/live/runs", json={**body, "merge_mode": "automatic"}, headers=headers).status_code
        == 422
    )

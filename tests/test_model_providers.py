"""Unit tests for multi-provider model adapters, SSRF policy, dynamic credentials, and probes."""

from __future__ import annotations

import json
import socket

import pytest
from sdlc_platform.live import catalog, models, probe_activities, tracing, worker
from sdlc_platform.live.policy import GateError
from sdlc_platform.live.url_policy import assert_safe_resolved_host, validate_endpoint_url


def test_url_policy_allows_https_and_local_loopback_and_blocks_ssrf(monkeypatch: pytest.MonkeyPatch) -> None:
    assert validate_endpoint_url("https://openrouter.ai/api/v1/") == "https://openrouter.ai/api/v1"
    assert validate_endpoint_url("http://127.0.0.1:11434/v1/") == "http://127.0.0.1:11434/v1"
    assert (
        validate_endpoint_url("http://host.docker.internal:11434/v1")
        == "http://host.docker.internal:11434/v1"
    )

    for bad_url in (
        "http://openrouter.ai/api/v1",
        "https://user:pass@openrouter.ai/api/v1",
        "https://openrouter.ai/api/v1?token=1",
        "https://openrouter.ai/api/v1#frag",
        "https://openrouter.ai/../v1",
        "http://postgres:5432/v1",
        "http://api:8000/v1",
        "http://live-worker:8000/v1",
    ):
        with pytest.raises(GateError):
            validate_endpoint_url(bad_url)

    def fake_getaddrinfo_private(host: str, port: int, type: int = 0) -> list[tuple]:
        del port, type
        ip = "169.254.169.254" if host == "metadata.example" else "10.0.0.5"
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 443))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo_private)
    with pytest.raises(GateError):
        assert_safe_resolved_host("https://metadata.example/v1")
    with pytest.raises(GateError):
        assert_safe_resolved_host("https://private.example/v1")

    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, port, type=0: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))],
    )
    assert assert_safe_resolved_host("https://public.example/v1") == "https://public.example/v1"

    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, port, type=0: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 11434))],
    )
    assert assert_safe_resolved_host("http://127.0.0.1:11434/v1") == "http://127.0.0.1:11434/v1"


def test_anthropic_strips_markdown_fences_and_tracks_usage(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict = {}

    def fake_post(url: str, headers: dict, payload: dict) -> dict:
        captured.update({"url": url, "headers": headers, "payload": payload})
        return {
            "id": "msg_1",
            "model": "claude-sonnet-4-6",
            "stop_reason": "end_turn",
            "content": [{"type": "text", "text": '```json\n{"ok": true, "mode": "claude"}\n```'}],
            "usage": {"input_tokens": 12, "output_tokens": 8},
        }

    monkeypatch.setattr(models, "post", fake_post)
    result = models.AnthropicProvider().generate(
        models.ModelRequest(model="claude-sonnet-4-6", system="sys", user="usr", max_output_tokens=128),
        "ant-test-key",
    )
    assert result.data == {"ok": True, "mode": "claude"}
    assert result.usage["total_tokens"] == 20
    assert captured["headers"]["x-api-key"] == "ant-test-key"
    assert "raw JSON object only" in captured["payload"]["system"]


def test_gemini_provider_generate_check_and_list(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[tuple[str, dict]] = []

    def fake_post(url: str, headers: dict, payload: dict) -> dict:
        seen.append((url, payload))
        assert headers == {"x-goog-api-key": "gem-test-key"}
        return {
            "responseId": "resp-gem-1",
            "modelVersion": "gemini-2.5-pro",
            "candidates": [
                {
                    "finishReason": "STOP",
                    "content": {
                        "parts": [
                            {"thought": True, "text": "Reasoning trace before answer"},
                            {"text": '```json\n{"verdict": "ready"}\n```'},
                        ]
                    },
                }
            ],
            "usageMetadata": {"promptTokenCount": 14, "candidatesTokenCount": 6, "totalTokenCount": 20},
        }

    monkeypatch.setattr(models, "post", fake_post)
    monkeypatch.setattr(
        models,
        "get_json",
        lambda url, headers: {
            "models": [
                {"name": "models/gemini-2.5-pro", "supportedGenerationMethods": ["generateContent"]},
                {"name": "models/text-embedding-004", "supportedGenerationMethods": ["embedContent"]},
            ]
        },
    )

    provider = models.GeminiProvider()
    res = provider.generate(
        models.ModelRequest(model="gemini-2.5-pro", system="s", user="u", max_output_tokens=200),
        "gem-test-key",
    )
    assert res.data == {"verdict": "ready"}
    assert res.model == "gemini-2.5-pro"
    assert res.usage["input_tokens"] == 14
    assert res.usage["output_tokens"] == 6
    assert res.usage["total_tokens"] == 20
    assert seen[0][0].endswith("/gemini-2.5-pro:generateContent")
    assert provider.list_models("gem-test-key") == ["gemini-2.5-pro"]


def test_openai_compatible_provider_local_no_auth_and_list_models(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, port, type=0: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 11434))],
    )
    seen_headers: list[dict] = []

    def fake_post(url: str, headers: dict, payload: dict) -> dict:
        assert url == "http://127.0.0.1:11434/v1/chat/completions"
        seen_headers.append(headers)
        assert payload["response_format"] == {"type": "json_object"}
        return {
            "id": "chatcmpl-local-1",
            "model": "qwen2.5-coder:32b",
            "choices": [{"finish_reason": "stop", "message": {"content": '{"status": "ok"}'}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
        }

    monkeypatch.setattr(models, "post", fake_post)
    monkeypatch.setattr(
        models,
        "get_json",
        lambda url, headers: {"data": [{"id": "qwen2.5-coder:32b"}, {"id": "llama3.3:70b"}]},
    )

    provider = models.OpenAICompatibleProvider()
    res = provider.generate(
        models.ModelRequest(
            model="qwen2.5-coder:32b",
            system="sys",
            user="usr",
            max_output_tokens=256,
            base_url="http://127.0.0.1:11434/v1/",
        ),
        "",
    )
    assert res.data == {"status": "ok"}
    assert seen_headers == [{}]
    provider.check_access("qwen2.5-coder:32b", "", base_url="http://127.0.0.1:11434/v1")
    assert provider.list_models("", base_url="http://127.0.0.1:11434/v1") == [
        "llama3.3:70b",
        "qwen2.5-coder:32b",
    ]


def test_dynamic_provider_env_file_reloads_credentials_and_redacts_traces(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env_file = tmp_path / "providers.env"
    dynamic_gemini = "AIza" + "9" * 35
    dynamic_custom = "custom-endpoint-secret-token-value-123"
    env_file.write_text(
        "\n".join(
            [
                f"LIVE_GEMINI_API_KEY={dynamic_gemini}",
                f"LIVE_COMPAT_OPENROUTER_API_KEY={dynamic_custom}",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    monkeypatch.delenv("LIVE_GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("LIVE_OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("LIVE_ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("SDLC_PROVIDERS_ENV_FILE", str(env_file))

    assert models.credential("gemini") == dynamic_gemini
    assert models.credential("openai_compatible", slot="openrouter") == dynamic_custom
    assert models.credential("openai_compatible", slot="local_ollama", auth_required=False) == ""
    assert dynamic_gemini in models.all_provider_secret_values()
    assert dynamic_custom in models.all_provider_secret_values()

    scrubbed = tracing._scrub_string(f"leak1={dynamic_gemini} leak2={dynamic_custom}", 400)
    assert dynamic_gemini not in scrubbed
    assert dynamic_custom not in scrubbed
    assert scrubbed.count("[REDACTED]") == 2


def test_worker_readiness_with_anthropic_only_and_catalog_validation(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env_file = tmp_path / "providers.env"
    env_file.write_text("LIVE_ANTHROPIC_API_KEY=ant-file-key-only\n", encoding="utf-8")
    monkeypatch.setenv("SDLC_PROVIDERS_ENV_FILE", str(env_file))
    monkeypatch.delenv("LIVE_MODEL", raising=False)
    monkeypatch.delenv("LIVE_PROVIDER", raising=False)
    monkeypatch.delenv("LIVE_OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("LIVE_GEMINI_API_KEY", raising=False)

    monkeypatch.setenv("LIVE_GITHUB_TOKEN", "ghp-test-token")
    monkeypatch.setenv("LIVE_SANDBOX_IMAGE", "sdlc-sandbox:test")
    monkeypatch.setenv("LIVE_NODE_SANDBOX_IMAGE", "")
    monkeypatch.setattr(worker, "image_id", lambda: "sha256:test")
    monkeypatch.setattr(worker, "profile", lambda: {"repository": "owner/repo"})

    status = worker.readiness()
    assert status["ready"] is True
    assert status["provider_availability"]["anthropic"] is True
    assert status["provider_availability"]["openai"] is False

    cat = catalog.model_catalog(provider_availability=status["provider_availability"])
    by_pm = {(opt["provider"], opt["model"]): opt for opt in cat["options"]}
    assert by_pm[("anthropic", "claude-sonnet-4-6")]["available"] is True
    assert by_pm[("openai", "gpt-4.1")]["available"] is False

    called: list[tuple[str, str, str, str | None]] = []

    class DummyAdapter:
        def check_access(self, model: str, api_key: str, base_url: str | None = None) -> None:
            called.append((model, api_key, base_url or "", base_url))

    monkeypatch.setitem(models.PROVIDERS, "gemini", DummyAdapter())
    monkeypatch.setenv("LIVE_GEMINI_API_KEY", "gem-key")
    catalog.validate_model_access({"roles": {"planner": {"provider": "gemini", "model": "gemini-2.5-pro"}}})
    assert called[0][0] == "gemini-2.5-pro"
    assert called[0][1] == "gem-key"


def test_probe_activities_require_confirmation_for_paid_call(monkeypatch: pytest.MonkeyPatch) -> None:
    unconfirmed = probe_activities.live_probe_model_json(
        {"provider": "anthropic", "model": "claude-sonnet-4-6", "confirmed": False}
    )
    assert unconfirmed["ok"] is False
    assert "confirmation" in unconfirmed["error"].lower()

    monkeypatch.setenv("LIVE_ANTHROPIC_API_KEY", "ant-probe-key")
    monkeypatch.setattr(
        probe_activities.PROVIDERS["anthropic"],
        "list_models",
        lambda key, base_url=None: ["claude-opus-4-6", "claude-sonnet-4-6"],
    )
    discovered = probe_activities.live_probe_provider({"action": "discover", "provider": "anthropic"})
    assert discovered == {
        "ok": True,
        "provider": "anthropic",
        "endpoint_id": None,
        "models": ["claude-opus-4-6", "claude-sonnet-4-6"],
    }

    monkeypatch.setattr(
        probe_activities.PROVIDERS["anthropic"],
        "generate",
        lambda req, key: models.ModelResponse({"ok": True}, req.model, "resp-probe", {"total_tokens": 11}),
    )
    smoke = probe_activities.live_probe_model_json(
        {"action": "json_smoke", "provider": "anthropic", "model": "claude-sonnet-4-6", "confirmed": True}
    )
    assert smoke["ok"] is True
    assert smoke["model"] == "claude-sonnet-4-6"
    assert smoke["usage"] == {"total_tokens": 11}


def test_url_policy_probe_and_workflow_edge_branches(monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio

    from sdlc_platform.live import model_probe

    # url_policy remaining defensive branches
    for bad in (123, " ", "https://", "https://example.com/" + "a" * 260):
        with pytest.raises(GateError):
            validate_endpoint_url(bad)  # type: ignore[arg-type]

    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **kw: (_ for _ in ()).throw(OSError("nx")))
    with pytest.raises(GateError, match="could not be resolved"):
        assert_safe_resolved_host("https://missing.example/v1")

    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **kw: [])
    with pytest.raises(GateError, match="no network addresses"):
        assert_safe_resolved_host("https://empty.example/v1")

    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **kw: [(2, 1, 6, "", ("not-an-ip", 443))])
    with pytest.raises(GateError, match="invalid IP"):
        assert_safe_resolved_host("https://badip.example/v1")

    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **kw: [(2, 1, 6, "", ("93.184.216.34", 80))])
    with pytest.raises(GateError, match="loopback or Docker host"):
        assert_safe_resolved_host("http://127.0.0.1:11434/v1")

    # probe_activities branches: unsupported provider, missing model, check success, provider error, smoke invalid/fail
    assert probe_activities.live_probe_provider({"provider": "unknown"})["ok"] is False
    monkeypatch.setenv("LIVE_OPENAI_API_KEY", "sk-" + "p" * 20)
    assert (
        probe_activities.live_probe_provider({"action": "check", "provider": "openai", "model": ""})["ok"]
        is False
    )

    monkeypatch.setattr(
        probe_activities.PROVIDERS["openai"], "check_access", lambda m, k, base_url=None: None
    )
    checked = probe_activities.live_probe_provider(
        {"action": "check", "provider": "openai", "model": "gpt-4.1"}
    )
    assert checked["ok"] is True

    def raise_gate(*a, **kw):
        raise GateError("denied")

    monkeypatch.setattr(probe_activities.PROVIDERS["openai"], "check_access", raise_gate)
    assert (
        probe_activities.live_probe_provider({"action": "check", "provider": "openai", "model": "gpt-4.1"})[
            "error"
        ]
        == "denied"
    )

    assert (
        probe_activities.live_probe_model_json({"confirmed": True, "provider": "unknown", "model": "x"})["ok"]
        is False
    )

    def raise_key_error(req, key):
        raise ValueError("bad json")

    monkeypatch.setattr(probe_activities.PROVIDERS["openai"], "generate", raise_key_error)
    assert probe_activities.live_probe_model_json(
        {"confirmed": True, "provider": "openai", "model": "gpt-4.1"}
    ) == {
        "ok": False,
        "error": "Model failed JSON compatibility check",
    }

    # ModelProbeWorkflow routing directly
    seen_activities: list[str] = []

    async def fake_execute_activity(name, req, **kw):
        seen_activities.append(name)
        return {"ok": True, "activity": name}

    monkeypatch.setattr(model_probe.workflow, "execute_activity", fake_execute_activity)
    r1 = asyncio.run(model_probe.ModelProbeWorkflow().run({"action": "discover", "provider": "openai"}))
    r2 = asyncio.run(model_probe.ModelProbeWorkflow().run({"action": "json_smoke", "provider": "openai"}))
    assert r1["activity"] == "live_probe_provider"
    assert r2["activity"] == "live_probe_model_json"
    assert seen_activities == ["live_probe_provider", "live_probe_model_json"]


def test_api_effective_live_state_uses_worker_config_without_api_keys(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sdlc_platform import api

    for var in (
        "LIVE_MODEL",
        "LIVE_MODEL_PROVIDER",
        "LIVE_MODEL_API_KEY",
        "LIVE_OPENAI_API_KEY",
        "LIVE_ANTHROPIC_API_KEY",
        "LIVE_GEMINI_API_KEY",
    ):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("SDLC_PROVIDERS_ENV_FILE", str(tmp_path / "missing-providers.env"))
    monkeypatch.setenv("LIVE_MODEL_CATALOG", "deploy/model-catalog.json")
    monkeypatch.setattr(catalog, "list_model_endpoints", list)
    monkeypatch.setattr(catalog, "list_custom_models", lambda enabled_only=True: [])

    worker_state = {
        "ready": True,
        "provider_availability": {"openai": True, "anthropic": True, "gemini": True},
        "model_config": {
            "roles": {
                role: {"provider": "openai", "model": "gpt-5.4-2026-03-05", "reasoning_effort": "low"}
                for role in models.ROLES
            },
            "max_output_tokens": 24000,
            "max_calls": 10,
            "max_repairs": 3,
            "max_context_bytes": 360000,
            "prompt_version": "python-v26-commit-context",
        },
    }

    effective = api._effective_live_state(worker_state)
    assert effective["ready"] is True
    options = effective["model_catalog"]["options"]
    by_pm = {(opt["provider"], opt["model"]): opt for opt in options}
    assert by_pm[("openai", "gpt-5.4-2026-03-05")]["available"] is True
    assert by_pm[("anthropic", "claude-sonnet-4-6")]["available"] is True
    assert by_pm[("gemini", "gemini-2.5-pro")]["available"] is True
    assert by_pm[("gemini", "gemini-2.5-flash")]["available"] is True


def test_json_object_extracts_largest_valid_object_from_prose_and_fences() -> None:
    prose = (
        'Path {id} inline {"status": "ok"} followed by fenced output:\n'
        "```json\n"
        '{"files": [{"path": "README.md", "content": "```bash\\necho hi\\n```"}], "summary": "done"}\n'
        "```\n"
        "Done!"
    )
    extracted = models.json_object(prose)
    assert extracted["summary"] == "done"
    assert extracted["files"][0]["path"] == "README.md"

    assert models.json_object('Result:\n{"ok": true}') == {"ok": True}

    with pytest.raises(json.JSONDecodeError):
        models.json_object('Result: {"unterminated": ')
    with pytest.raises(json.JSONDecodeError):
        models.json_object("No json here")


def test_gemini_response_schema_and_provider_wiring(monkeypatch: pytest.MonkeyPatch) -> None:
    from sdlc_platform.backlog.models import AIResult
    from sdlc_platform.epics.models import Proposal
    from sdlc_platform.live.policy import Changes, Plan, PlanDiscussion, RepairChanges, Review

    for schema_cls in (Plan, PlanDiscussion, Changes, RepairChanges, Review, AIResult, Proposal):
        converted = models._gemini_response_schema(schema_cls.model_json_schema())
        dumped = json.dumps(converted)
        assert '"$defs"' not in dumped
        assert '"$ref"' not in dumped
        assert '"additionalProperties"' not in dumped
        assert converted["type"] == "object"

    proposal_converted = models._gemini_response_schema(Proposal.model_json_schema())
    size_schema = proposal_converted["properties"]["tickets"]["items"]["properties"]["size"]
    assert size_schema == {"type": "string", "enum": ["S", "M", "L"], "nullable": True}

    seen_bodies: list[dict] = []

    def fake_post(url: str, headers: dict, body: dict) -> dict:
        seen_bodies.append(body)
        return {
            "responseId": "resp-g-schema",
            "modelVersion": "gemini-2.5-flash",
            "usageMetadata": {"promptTokenCount": 5, "candidatesTokenCount": 5, "total_tokens": 10},
            "candidates": [
                {
                    "finishReason": "STOP",
                    "content": {
                        "parts": [
                            {"text": '{"status":"passed","summary":"ok","findings":[],"criteria":["AC-1"]}'}
                        ]
                    },
                }
            ],
        }

    monkeypatch.setattr(models, "post", fake_post)
    res = models.GeminiProvider().generate(
        models.ModelRequest(
            model="gemini-2.5-flash",
            system="sys",
            user="usr",
            max_output_tokens=200,
            response_schema=Review.model_json_schema(),
        ),
        "gem-key",
    )
    assert res.data["status"] == "passed"
    assert seen_bodies[0]["generationConfig"]["responseSchema"]["type"] == "object"
    assert "properties" in seen_bodies[0]["generationConfig"]["responseSchema"]


@pytest.mark.parametrize("auth", [True, False])
def test_compatible_only_catalog_and_key_rotation(monkeypatch, auth):
    for name in list(models.os.environ):
        if name.startswith("LIVE_"):
            monkeypatch.delenv(name)
    secrets = {"LIVE_COMPAT_LOCAL_API_KEY": "first" if auth else ""}
    monkeypatch.setattr(models, "_lookup_secret", lambda name: secrets.get(name, ""))
    entries = [
        {
            "provider": "openai_compatible",
            "model": "example",
            "endpoint_id": "local",
            "base_url": "http://host.docker.internal:11434/v1",
            "auth_required": auth,
            "custom": True,
            "custom_id": "example-id",
        }
    ]
    monkeypatch.setattr(catalog, "raw_catalog_entries", lambda: entries)
    cfg = models.configuration()
    cat = catalog.model_catalog()
    choice = cat["options"][0]
    assert choice["custom_id"] == "example-id" and choice["available"]
    assert all(v["endpoint_id"] == "local" and v["auth_required"] is auth for v in cfg["roles"].values())
    selected = catalog.resolve_selection(cat["defaults"], cat, cfg)
    catalog.validate_run_configuration(selected)
    monkeypatch.setenv("LIVE_MODEL", "example")
    monkeypatch.setenv("LIVE_MODEL_PROVIDER", "openai_compatible")
    assert models.configuration() == cfg
    entries.append({**entries[0], "endpoint_id": "second"})
    with pytest.raises(GateError, match="ambiguous"):
        models.configuration()
    monkeypatch.setenv("LIVE_MODEL_ENDPOINT_ID", "local")
    assert models.configuration() == cfg
    secrets.clear()
    assert catalog.model_catalog()["options"][0]["available"] is not auth
    secrets["LIVE_COMPAT_LOCAL_API_KEY"] = "rotated"
    assert catalog.model_catalog()["options"][0]["available"]
    entries.clear()
    monkeypatch.setenv("LIVE_GITHUB_TOKEN", "test")
    monkeypatch.setenv("LIVE_SANDBOX_IMAGE", "test")
    assert worker.readiness()["model_unavailable"]
    with pytest.raises(GateError, match="registered"):
        catalog.validate_run_configuration(selected)


def test_empty_setup_catalog(monkeypatch):
    import asyncio

    from sdlc_platform import api

    async def empty():
        return {"ready": False}

    monkeypatch.setattr(api, "live_status", empty)
    monkeypatch.setattr(api, "get_model_profile", lambda: {"selection": None})
    monkeypatch.setattr(catalog, "raw_catalog_entries", list)
    result = asyncio.run(api.model_profile())
    assert result["catalog"]["defaults"] == {} and not result["ready"]

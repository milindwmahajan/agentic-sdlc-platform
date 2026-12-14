"""Wave 4 coverage suite: full API endpoints, storage helpers, and stacks default guidance."""

from __future__ import annotations

import asyncio
import os
from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient
from sdlc_platform import api, storage
from sdlc_platform.live.policy import GateError
from sdlc_platform.repositories import store as repo_store
from sdlc_platform.repositories.context import scope
from sdlc_platform.repositories.models import PILOT
from sdlc_platform.stacks import get_adapter
from temporalio.client import WorkflowExecutionStatus
from temporalio.exceptions import WorkflowAlreadyStartedError
from temporalio.service import RPCError, RPCStatusCode


def _reset_db(monkeypatch: pytest.MonkeyPatch) -> str:
    url = os.environ.get("TICKET_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Requires TICKET_TEST_DATABASE_URL")
    monkeypatch.setenv("DATABASE_URL", url)
    storage.migrate()
    with psycopg.connect(url, autocommit=True) as conn:
        tables = [
            r[0]
            for r in conn.execute(
                "SELECT tablename FROM pg_tables WHERE schemaname='public' AND tablename != 'schema_versions'"
            ).fetchall()
        ]
        if tables:
            conn.execute(f"TRUNCATE {', '.join(tables)} RESTART IDENTITY CASCADE")
        repo_store.migrate(conn)
    return url


def test_stacks_format_guidance_default_template() -> None:
    text = get_adapter("dotnet-xunit").format_guidance({})
    assert "Active build/lint preset:" in text


def test_storage_all_remaining_functions_and_edge_cases(monkeypatch: pytest.MonkeyPatch) -> None:
    _reset_db(monkeypatch)

    # reserve_live_run: repo=None (live_run_slot lines 137-138), repo=PILOT legacy mismatch (line 142)
    assert storage.reserve_live_run("live-legacy-1", "d1") is True
    assert storage.reserve_live_run("live-legacy-1", "d1") is True
    assert storage.reserve_live_run("live-other", "d2") is False
    assert storage.reserve_live_run("live-other", "d2", repository=PILOT) is False

    # runner_health missing/stale -> ready False, then write -> returns payload
    assert storage.runner_health()["ready"] is False
    health_payload = {"ready": True, "reason": "healthy", "timestamp": datetime.now(UTC).isoformat()}
    assert storage.runner_health(health_payload)["ready"] is True

    # save_snapshot & list_snapshots with repository scope
    storage.save_snapshot(
        {
            "id": "live-snap-1",
            "revision": 1,
            "mode": "live",
            "state": "planning",
            "repository": "org/custom-repo",
            "request_digest": "d" * 64,
        }
    )
    with scope({"repository": "org/custom-repo"}):
        snaps = storage.list_snapshots()
        assert [s["id"] for s in snaps] == ["live-snap-1"]
    assert storage.get_snapshot("live-snap-1")["id"] == "live-snap-1"

    # save_diagnostic, diagnostic_events, prune_diagnostics
    storage.save_diagnostic({"run_id": "live-snap-1", "diagnostic_id": str(uuid4()), "event": "test_event"})
    events = storage.diagnostic_events("live-snap-1")
    assert len(events) == 1 and events[0]["event"] == "test_event"
    storage.prune_diagnostics()

    # model_profile + merge_policy stale revision
    assert storage.get_model_profile() == {"revision": 0, "selection": None}
    saved_mp = storage.save_model_profile({"planner": "id1"}, 0)
    assert saved_mp["revision"] == 1
    assert storage.get_model_profile()["revision"] == 1
    assert storage.save_model_profile({"planner": "id2"}, 0) is None
    assert storage.save_merge_policy("automatic", 99) is None

    # model_endpoints & custom_models CRUD + psycopg.Error fallback
    ep = storage.save_model_endpoint("ep-1", "Local EP", "https://vllm.example.com/v1", True)
    assert ep["id"] == "ep-1"
    assert [e["id"] for e in storage.list_model_endpoints()] == ["ep-1"]

    cm = storage.save_custom_model(
        "cm-1",
        "openai_compatible",
        "qwen2.5-coder",
        reasoning_effort=None,
        endpoint_id="ep-1",
        display_label="Qwen",
    )
    assert cm["enabled"] is True
    assert [m["id"] for m in storage.list_custom_models(enabled_only=True)] == ["cm-1"]
    assert storage.delete_custom_model("cm-1") is True
    assert storage.delete_custom_model("cm-1") is False

    storage.save_custom_model("cm-2", "openai_compatible", "llama3", endpoint_id="ep-1")
    assert storage.delete_model_endpoint("ep-1") is True
    assert storage.delete_model_endpoint("ep-1") is False
    assert storage.list_custom_models() == []

    with monkeypatch.context() as p_err:
        p_err.setattr(storage, "connection", lambda: (_ for _ in ()).throw(psycopg.Error("db err")))
        assert storage.list_model_endpoints() == []
        assert storage.list_custom_models() == []


def test_api_validators_lifespan_middleware_and_routes(monkeypatch: pytest.MonkeyPatch) -> None:
    _reset_db(monkeypatch)
    monkeypatch.setenv("LIVE_MODEL", "gpt-4.1")
    monkeypatch.setenv("LIVE_MODEL_PROVIDER", "openai")
    monkeypatch.setenv("LIVE_OPENAI_API_KEY", "sk-" + "a" * 20)
    monkeypatch.setenv("LIVE_GITHUB_TOKEN", "ghp-test-token")
    monkeypatch.setenv("LIVE_SANDBOX_IMAGE", "sha256:" + "a" * 64)
    monkeypatch.setenv("LIVE_MAX_COMPLETION_TOKENS", "1200")
    monkeypatch.setenv("LIVE_MAX_CALLS", "7")
    monkeypatch.setenv("LIVE_MAX_REPAIRS", "2")
    monkeypatch.setenv("LIVE_MAX_CONTEXT_BYTES", "180000")

    # Pydantic model validators (lines 53, 75-77, 145)
    req_ok = api.Requirement(
        title="Good Title", requirement="Enough text here for validation.", criteria=["Valid AC"]
    )
    assert req_ok.title == "Good Title"
    rev_ok = api.Command(
        command_id=uuid4(),
        expected_revision=0,
        action="revise",
        requirement="Enough text here for revision.",
        criteria=["Valid criterion"],
    )
    assert rev_ok.action == "revise"
    with pytest.raises(ValueError, match="Invalid acceptance criterion"):
        api.Command(
            command_id=uuid4(),
            expected_revision=0,
            action="revise",
            requirement="Enough text here for revision.",
            criteria=["   "],
        )
    with pytest.raises(ValueError, match="cannot be blank or oversized"):
        api.LiveRequirement(
            title="   ",
            requirement="Enough text here for requirement.",
            criteria=["Valid AC"],
        )

    # lifespan invalid mode + valid simulation connect
    async def _check_lifespan():
        monkeypatch.setenv("SDLC_MODE", "bad")
        with pytest.raises(RuntimeError, match="simulation or hybrid"):
            async with api.lifespan(api.app):
                pass
        monkeypatch.setenv("SDLC_MODE", "simulation")
        monkeypatch.setattr(
            api.Client, "connect", lambda *a, **kw: asyncio.sleep(0, result=SimpleNamespace(kind="temporal"))
        )
        async with api.lifespan(api.app):
            assert api.app.state.temporal.kind == "temporal"

    asyncio.run(_check_lifespan())

    # HTTP routes via TestClient (bypassing real Temporal connect in lifespan by pre-populating app.state.temporal or patching Client.connect)
    monkeypatch.setenv("SDLC_MODE", "hybrid")
    monkeypatch.setenv("SDLC_AUTH_MODE", "local")
    monkeypatch.setattr(api.Client, "connect", lambda *a, **kw: asyncio.sleep(0, result=SimpleNamespace()))

    with TestClient(
        api.app,
        headers={"origin": "http://localhost:4180", "x-sdlc-client": "local-demo"},
    ) as client:
        temporal_state = SimpleNamespace(
            mode="ok",
            snapshot={"request_digest": ""},
            exec_result={"ok": True, "ready": True},
        )

        class FakeHandle:
            def __init__(self, run_id: str):
                self.run_id = run_id

            async def describe(self):
                if temporal_state.mode == "not_found":
                    raise RPCError("not found", RPCStatusCode.NOT_FOUND, b"")
                if temporal_state.mode == "completed":
                    return SimpleNamespace(status=WorkflowExecutionStatus.COMPLETED)
                return SimpleNamespace(status=WorkflowExecutionStatus.RUNNING)

            async def result(self):
                return temporal_state.snapshot

            async def query(self, name):
                return temporal_state.snapshot

            async def execute_update(self, name, arg):
                if temporal_state.mode == "rejected":
                    return {"status": "rejected", "reason": "Bad command"}
                return {"status": "applied", "revision": 1}

        class FakeTemporal:
            service_client = SimpleNamespace(check_health=lambda: asyncio.sleep(0, result=None))

            async def start_workflow(self, name, data, **kw):
                if temporal_state.mode in {"already_started", "completed", "initializing"}:
                    raise WorkflowAlreadyStartedError(kw["id"], name)
                return FakeHandle(kw["id"])

            async def execute_workflow(self, name, data, **kw):
                if temporal_state.mode == "rpc_fail":
                    raise RuntimeError("temporal rpc failed")
                return temporal_state.exec_result

            def get_workflow_handle(self, run_id):
                return FakeHandle(run_id)

        api.app.state.temporal = FakeTemporal()

        # Middleware GateError when SDLC_REPOSITORY_REGISTRY=1 (lines 248-251)
        monkeypatch.setenv("SDLC_REPOSITORY_REGISTRY", "1")
        monkeypatch.setattr(
            api, "repository_execution", lambda r: (_ for _ in ()).throw(GateError("bad repo profile"))
        )
        r_mw = client.get("/v1/runs", headers={"X-SDLC-Repository": "org/missing"})
        assert r_mw.status_code == 409
        monkeypatch.setenv("SDLC_REPOSITORY_REGISTRY", "0")

        # Health + live/status + _effective_live_state + model-profile + custom models & endpoints
        storage.runner_health(
            {
                "ready": True,
                "reason": "ok",
                "provider_availability": {"openai": True, "anthropic": False, "gemini": False},
                "model_config": {
                    "roles": {
                        r: {"provider": "openai", "model": "gpt-4.1"}
                        for r in ("planner", "implementer", "test_author", "code_review", "security_review")
                    },
                    "max_output_tokens": 1200,
                    "max_calls": 10,
                    "max_repairs": 3,
                    "max_context_bytes": 360000,
                    "prompt_version": "python-v26-commit-context",
                },
            }
        )
        assert client.get("/v1/health").json()["pgvector"]

        with scope({"repository": "org/small", "registry_status": "ready", "max_calls": 4}):
            limited = client.get("/v1/live/status").json()
            assert not limited["ready"] and limited["execution_limit"] == 4
        with scope({"repository": "org/draft", "registry_status": "draft"}):
            st_draft = client.get("/v1/live/status").json()
            assert st_draft["ready"] is False and "passing preflight" in st_draft["reason"]
            with monkeypatch.context() as blocked:
                blocked.setattr(
                    api,
                    "runner_health",
                    lambda: {
                        "ready": False,
                        "disk_status": "blocked",
                        "reason": "Less than 2 GiB free disk space.",
                    },
                )
                status = client.get("/v1/live/status").json()
                assert (
                    not status["ready"]
                    and "disk space" in status["reason"]
                    and "passing preflight" in status["reason"]
                )

        with monkeypatch.context() as p_eff:
            p_eff.setattr(api, "model_catalog", lambda **kw: (_ for _ in ()).throw(GateError("bad cat")))
            eff_err = api._effective_live_state({"ready": True, "provider_availability": {"openai": True}})
            assert eff_err["ready"] is False

        assert client.get("/v1/model-profile").status_code == 200
        # POST model-profile when live runner unavailable -> 503 (line 341)
        with monkeypatch.context() as p_unavail:
            p_unavail.setenv("SDLC_MODE", "simulation")
            assert (
                client.post(
                    "/v1/model-profile",
                    json={
                        "selection": {
                            r: "x"
                            for r in (
                                "planner",
                                "implementer",
                                "test_author",
                                "code_review",
                                "security_review",
                            )
                        },
                        "expected_revision": 0,
                    },
                ).status_code
                == 503
            )

        prof_get = client.get("/v1/model-profile").json()
        defaults = prof_get["catalog"]["defaults"]
        assert (
            client.post("/v1/model-profile", json={"selection": defaults, "expected_revision": 0}).status_code
            == 200
        )

        # /v1/model-catalog/models & endpoints CRUD + all 422/404 validation paths
        assert (
            client.post(
                "/v1/model-catalog/models", json={"provider": "openai", "model": " gpt-4.1 "}
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/v1/model-catalog/models",
                json={"provider": "anthropic", "model": "claude-3-7", "reasoning_effort": "low"},
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/v1/model-catalog/models", json={"provider": "openai_compatible", "model": "qwen"}
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/v1/model-catalog/models",
                json={"provider": "openai_compatible", "model": "qwen", "endpoint_id": "missing"},
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/v1/model-catalog/models",
                json={"provider": "openai", "model": "gpt-4.1", "endpoint_id": "ep-1"},
            ).status_code
            == 422
        )

        # Endpoints validation error + create + custom compat model + delete both
        assert (
            client.post(
                "/v1/model-catalog/endpoints",
                json={"id": "bad", "display_name": "Bad", "base_url": "http://169.254.169.254/latest"},
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/v1/model-catalog/endpoints",
                json={
                    "id": "ep-ok",
                    "display_name": "Valid EP",
                    "base_url": "https://llm.example.com/v1",
                    "auth_required": True,
                },
            ).status_code
            == 201
        )
        for identifier in ["ep-ok", "ep_ok"]:
            conflict = client.post(
                "/v1/model-catalog/endpoints",
                json={"id": identifier, "display_name": "Other", "base_url": "https://other.example.com/v1"},
            )
            assert conflict.status_code == 409
        created_cm = client.post(
            "/v1/model-catalog/models",
            json={
                "provider": "openai_compatible",
                "model": "qwen2.5",
                "endpoint_id": "ep-ok",
                "display_label": "Qwen",
            },
        ).json()
        assert client.delete(f"/v1/model-catalog/models/{created_cm['id']}").status_code == 200
        assert client.delete("/v1/model-catalog/models/does-not-exist").status_code == 404
        assert client.delete("/v1/model-catalog/endpoints/ep-ok").status_code == 200
        assert client.delete("/v1/model-catalog/endpoints/missing-ep").status_code == 404

        # /v1/model-catalog/probe all paths
        assert (
            client.post(
                "/v1/model-catalog/endpoints",
                json={
                    "id": "ep-probe",
                    "display_name": "Probe EP",
                    "base_url": "https://llm.example.com/v1",
                    "auth_required": False,
                },
            ).status_code
            == 201
        )
        with monkeypatch.context() as p_sim:
            p_sim.setenv("SDLC_MODE", "simulation")
            assert (
                client.post(
                    "/v1/model-catalog/probe", json={"action": "discover", "provider": "openai"}
                ).status_code
                == 503
            )
        assert (
            client.post(
                "/v1/model-catalog/probe", json={"action": "discover", "provider": "openai_compatible"}
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/v1/model-catalog/probe",
                json={"action": "discover", "provider": "openai_compatible", "endpoint_id": "none"},
            ).status_code
            == 422
        )

        temporal_state.exec_result = {"ok": True, "models": ["m1"]}
        assert (
            client.post(
                "/v1/model-catalog/probe",
                json={
                    "action": "json_smoke",
                    "provider": "openai",
                    "model": "gpt-4.1",
                    "reasoning_effort": "low",
                    "confirmed": True,
                },
            ).status_code
            == 200
        )
        assert (
            client.post(
                "/v1/model-catalog/probe",
                json={"action": "discover", "provider": "openai_compatible", "endpoint_id": "ep-probe"},
            ).status_code
            == 200
        )
        temporal_state.exec_result = {"ok": False, "error": "bad probe"}
        assert (
            client.post(
                "/v1/model-catalog/probe", json={"action": "discover", "provider": "openai"}
            ).status_code
            == 422
        )
        temporal_state.mode = "rpc_fail"
        assert (
            client.post(
                "/v1/model-catalog/probe", json={"action": "discover", "provider": "openai"}
            ).status_code
            == 503
        )
        temporal_state.mode = "ok"

        # /v1/merge-policy & /check
        assert client.get("/v1/merge-policy").status_code == 200
        with monkeypatch.context() as p_sim:
            p_sim.setenv("SDLC_MODE", "simulation")
            assert client.post("/v1/merge-policy/check").status_code == 503
        temporal_state.mode = "rpc_fail"
        assert client.post("/v1/merge-policy/check").status_code == 503
        temporal_state.mode = "ok"
        assert (
            client.post("/v1/merge-policy", json={"mode": "manual", "expected_revision": 99}).status_code
            == 409
        )

        # /v1/live/runs all paths
        with monkeypatch.context() as p_br:

            async def fake_broker(req, args):
                return {"readiness": {"reasons": ["bad"]}}

            p_br.setattr("sdlc_platform.tickets.routes.broker", fake_broker)
            assert (
                client.post(
                    "/v1/live/runs",
                    json={
                        "title": "Issue title ok",
                        "requirement": "Long enough requirement.",
                        "criteria": ["AC1"],
                        "issue_number": 5,
                    },
                    headers={"idempotency-key": str(uuid4())},
                ).status_code
                == 422
            )

        live_body = {
            "title": "Live Run Title",
            "requirement": "Long enough requirement text.",
            "criteria": ["AC1 works"],
            "merge_mode": "repository_default",
        }
        temporal_state.mode = "not_found"
        idem_1 = str(uuid4())
        monkeypatch.setattr(api, "require_ready", lambda: {"repository": "example/task-tracker-pilot"})
        assert (
            client.post("/v1/live/runs", json=live_body, headers={"idempotency-key": idem_1}).status_code
            == 202
        )
        r_slot_busy = client.post("/v1/live/runs", json=live_body, headers={"idempotency-key": str(uuid4())})
        assert r_slot_busy.status_code == 409

        # Free repo slot + trigger WorkflowAlreadyStartedError for completed & mismatch
        idem_2 = str(uuid4())
        with psycopg.connect(os.environ["DATABASE_URL"], autocommit=True) as conn:
            conn.execute("TRUNCATE live_run_slot, repository_run_slots")
        from uuid import NAMESPACE_URL, uuid5

        from sdlc_platform.domain import digest as dom_digest

        idem_2_run_id = "live-" + str(uuid5(NAMESPACE_URL, idem_2))
        req_digest = dom_digest(
            {
                "title": live_body["title"],
                "requirement": live_body["requirement"],
                "criteria": live_body["criteria"],
                "issue_number": None,
                "merge_mode": "repository_default",
                "repository": "example/task-tracker-pilot",
            }
        )
        temporal_state.mode = "completed"
        temporal_state.snapshot = {
            "id": idem_2_run_id,
            "revision": 1,
            "request_digest": req_digest,
            "mode": "live",
            "state": "pr_opened",
        }
        assert (
            client.post("/v1/live/runs", json=live_body, headers={"idempotency-key": idem_2}).status_code
            == 202
        )
        # Saved snapshot mismatch 409 + match 202 (lines 517-519)
        assert (
            client.post(
                "/v1/live/runs",
                json={**live_body, "title": "Changed Title"},
                headers={"idempotency-key": idem_2},
            ).status_code
            == 409
        )
        assert (
            client.post("/v1/live/runs", json=live_body, headers={"idempotency-key": idem_2}).status_code
            == 202
        )

        idem_3 = str(uuid4())
        temporal_state.mode = "already_started"
        temporal_state.snapshot = {"request_digest": "wrong"}
        assert (
            client.post("/v1/live/runs", json=live_body, headers={"idempotency-key": idem_3}).status_code
            == 409
        )
        temporal_state.mode = "ok"

        # /v1/runs POST simulation + WorkflowAlreadyStartedError mismatch/initializing
        sim_body = {
            "title": "Sim Title",
            "requirement": "Enough requirement text for sim.",
            "criteria": ["AC1"],
        }
        sim_k = str(uuid4())
        assert client.post("/v1/runs", json=sim_body, headers={"idempotency-key": sim_k}).status_code == 202
        temporal_state.mode = "already_started"
        temporal_state.snapshot = {"request_digest": "mismatch"}
        assert client.post("/v1/runs", json=sim_body, headers={"idempotency-key": sim_k}).status_code == 409
        temporal_state.snapshot = {}
        assert client.post("/v1/runs", json=sim_body, headers={"idempotency-key": sim_k}).status_code == 409

        # /v1/runs/{run_id} GET: archived recovery queued (635), running query (643), empty snapshot 503 (645)
        storage.save_snapshot(
            {"id": "rec-q-1", "revision": 1, "recovery_of": "p1", "state": "queued", "mode": "live"}
        )
        temporal_state.mode = "not_found"
        assert client.get("/v1/runs/rec-q-1").json()["workflow_status"] == "queued"

        temporal_state.mode = "already_started"
        temporal_state.snapshot = {}
        assert client.get("/v1/runs/rec-q-1").status_code == 503
        temporal_state.snapshot = {"id": "run-live", "state": "planning"}
        assert client.get("/v1/runs/run-live").json()["workflow_status"] == "running"

        # /v1/runs/{run_id}/commands: closed 409, rejected 409, applied 200
        temporal_state.mode = "completed"
        cmd_body = {"command_id": str(uuid4()), "expected_revision": 0, "action": "cancel"}
        assert client.post("/v1/runs/run-live/commands", json=cmd_body).status_code == 409
        temporal_state.mode = "rejected"
        assert client.post("/v1/runs/run-live/commands", json=cmd_body).status_code == 409
        temporal_state.mode = "ok"
        assert client.post("/v1/runs/run-live/commands", json=cmd_body).status_code == 200

        # /v1/runs/{run_id}/diagnostics: 404 & 200, /v1/operations: 200
        assert client.get("/v1/runs/no-such-run/diagnostics").status_code == 404
        assert client.get("/v1/runs/rec-q-1/diagnostics").status_code == 200
        monkeypatch.setattr(
            "sdlc_platform.operations.health", lambda t: asyncio.sleep(0, result={"ok": True})
        )
        assert client.get("/v1/operations").json() == {"ok": True}


def test_repository_model_overrides_do_not_change_global_selection(monkeypatch):
    from sdlc_platform.repositories import store
    from sdlc_platform.repositories.models import ModelSelection

    _reset_db(monkeypatch)
    defaults = dict.fromkeys(ModelSelection.model_fields, "global")
    selection = {**defaults, "planner": "special"}
    storage.save_model_profile(defaults, 0)
    item = store.save(
        {
            "slug": "team/scoped",
            "display_name": "Scoped",
            "model_selection": selection,
            "execution_call_limit": 6,
            "run_budget_cents": 1025,
        }
    )
    with scope(store.execution(item["slug"])):
        profile = storage.get_model_profile()
        assert profile["global_selection"] == defaults
        assert profile["selection"] == selection
        assert profile["project_override"] == "team/scoped"
        assert store.execution(item["slug"])["execution_call_limit"] == 6
        assert store.execution(item["slug"])["run_budget_cents"] == 1025
    assert storage.get_model_profile() == {"revision": 1, "selection": defaults}
    limits = {"max_calls": 7, "max_completion_tokens": 123, "max_context_bytes": 1234, "max_repairs": 2}
    slug = item["slug"]
    store.doctor_result(slug, 1, {"ready": True}, {**store.execution(slug), **limits})
    for revision in [2, 3]:
        store.save({"slug": slug, "display_name": "Updated"}, revision)
        project = store.execution(slug)
        assert all(project[k] == v for k, v in limits.items())
        assert "execution_call_limit" not in project
        assert "run_budget_cents" not in project
        assert "model_selection" not in project
    storage.runner_health({"ready": True, "model_config": {"max_calls": 10}})
    with scope(project):
        config = storage.runner_health()["model_config"]
        assert config["max_calls"] == 7 and config["max_output_tokens"] == 123
    assert storage.runner_health()["model_config"] == {"max_calls": 10}

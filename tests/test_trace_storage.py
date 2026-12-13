import asyncio
import os
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi.testclient import TestClient
from sdlc_platform import api, operations, storage
from sdlc_platform.live import tracing
from sdlc_platform.live import worker as live_worker


def test_storage_trace_helpers_and_overlay(monkeypatch):
    executed = []

    class FakeConn:
        def __init__(self, row=None):
            self.row = row

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def execute(self, sql, params=None):
            executed.append((sql, params))
            return SimpleNamespace(fetchone=lambda: self.row)

    # save_run_trace
    monkeypatch.setattr(storage, "connection", lambda: FakeConn())
    storage.save_run_trace("run-1", "trace-uuid", "proj", "https://smith.langchain.com/r/1", "scrubbed")
    assert "INSERT INTO run_traces" in executed[0][0]
    assert executed[0][1][0] == "run-1"

    # get_run_trace missing vs present
    monkeypatch.setattr(storage, "connection", lambda: FakeConn(None))
    assert storage.get_run_trace("run-missing") is None
    monkeypatch.setattr(
        storage,
        "connection",
        lambda: FakeConn(("langsmith", "tid-1", "proj", "https://smith.langchain.com/r/1", "scrubbed")),
    )
    row = storage.get_run_trace("run-1")
    assert row == {
        "provider": "langsmith",
        "trace_id": "tid-1",
        "project": "proj",
        "trace_url": "https://smith.langchain.com/r/1",
        "trace_mode": "scrubbed",
    }

    # get_run_trace_dotted_order missing vs empty vs present
    monkeypatch.setattr(storage, "connection", lambda: FakeConn(None))
    assert storage.get_run_trace_dotted_order("run-missing") is None
    monkeypatch.setattr(storage, "connection", lambda: FakeConn((None,)))
    assert storage.get_run_trace_dotted_order("run-empty") is None
    monkeypatch.setattr(storage, "connection", lambda: FakeConn(("20261209T000000Z123",)))
    assert storage.get_run_trace_dotted_order("run-1") == "20261209T000000Z123"

    # trace_overlay guards: empty/missing id, no DATABASE_URL, exception, missing row, present row
    assert storage.trace_overlay(None) is None
    assert storage.trace_overlay({}) == {}
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert storage.trace_overlay({"id": "run-1"}) == {"id": "run-1"}

    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@localhost/db")
    monkeypatch.setattr(storage, "get_run_trace", lambda _: (_ for _ in ()).throw(RuntimeError("db down")))
    assert storage.trace_overlay({"id": "run-1"}) == {"id": "run-1"}

    monkeypatch.setattr(storage, "get_run_trace", lambda _: None)
    assert storage.trace_overlay({"id": "run-1"}) == {"id": "run-1"}

    monkeypatch.setattr(storage, "get_run_trace", lambda _: row)
    overlaid = storage.trace_overlay({"id": "run-1", "state": "pr_opened"})
    assert overlaid["trace"] == row


def test_migrate_creates_schema_14_and_operations_checks_it(monkeypatch):
    sqls = []

    class FakeConn:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def execute(self, sql, params=None):
            sqls.append(sql)
            return SimpleNamespace(fetchone=lambda: ("0.8.0",) if "pg_extension" in sql else (14,))

    monkeypatch.setattr(storage, "connection", lambda: FakeConn())
    # Stub module migrations so we isolate storage.migrate() cleanly
    for mod in (
        "sdlc_platform.tickets.store",
        "sdlc_platform.backlog.store",
        "sdlc_platform.prs.store",
        "sdlc_platform.repositories.store",
        "sdlc_platform.retrieval",
        "sdlc_platform.auth",
        "sdlc_platform.governance",
    ):
        monkeypatch.setattr(f"{mod}.migrate", lambda conn: None)

    storage.migrate()
    joined = "\n".join(sqls)
    assert "CREATE TABLE IF NOT EXISTS run_traces" in joined
    assert "VALUES (14)" in joined

    monkeypatch.setattr(operations, "connection", lambda: FakeConn())
    db_status = operations.database()
    assert db_status["status"] == "ok" and db_status["schema_version"] == 14


def test_operations_health_sanitizes_tracing_status(monkeypatch):
    monkeypatch.setattr(
        operations, "database", lambda: {"status": "ok", "pgvector": "0.8.0", "schema_version": 14}
    )
    monkeypatch.setattr(operations, "watcher", lambda: {"healthy": True})
    monkeypatch.setattr(
        operations,
        "runner_health",
        lambda: {
            "ready": True,
            "sandbox": "ok",
            "tracing": {
                "enabled": True,
                "mode": "scrubbed",
                "project": "sdlc-proj",
                "api_key": "do-not-leak",
            },
        },
    )
    res = asyncio.run(
        operations.health(
            SimpleNamespace(service_client=SimpleNamespace(check_health=AsyncMock(return_value=True)))
        )
    )
    assert res["tracing"] == {"enabled": True, "mode": "scrubbed", "project": "sdlc-proj"}
    assert "do-not-leak" not in str(res)

    monkeypatch.setattr(
        operations,
        "runner_health",
        lambda: {
            "ready": True,
            "sandbox": "ok",
            "tracing": {"enabled": True, "mode": "evil", "project": "x" * 200},
        },
    )
    res2 = asyncio.run(
        operations.health(
            SimpleNamespace(service_client=SimpleNamespace(check_health=AsyncMock(return_value=True)))
        )
    )
    assert res2["tracing"] == {"enabled": True, "mode": "off", "project": None}


def test_api_runs_and_live_worker_readiness_include_trace(monkeypatch):
    monkeypatch.setenv("SDLC_MODE", "simulation")
    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    monkeypatch.setenv("LANGSMITH_API_KEY", "lsv2_pt_" + "z" * 20)
    monkeypatch.setenv("SDLC_TRACE_MODE", "scrubbed")
    monkeypatch.setenv("LIVE_GITHUB_TOKEN", "ghp_" + "a" * 20)
    monkeypatch.setenv("LIVE_MODEL", "gpt-4.1")
    monkeypatch.setenv("LIVE_SANDBOX_IMAGE", "sha256:" + "a" * 64)
    monkeypatch.setenv("LIVE_OPENAI_API_KEY", "sk-" + "b" * 20)
    monkeypatch.setattr(live_worker, "image_id", lambda: "sha256:" + "a" * 64)
    monkeypatch.setattr("sdlc_platform.operations.disk", lambda *a: {"status": "ok"})

    ready = live_worker.readiness()
    monkeypatch.setenv("SDLC_HOST_DISK_PROBE", "/host")
    monkeypatch.setattr(
        "sdlc_platform.operations.disk", lambda path="/": {"status": "blocked" if path == "/host" else "ok"}
    )
    blocked = live_worker.readiness()
    assert not blocked["ready"] and blocked["disk_status"] == "blocked" and "2 GiB" in blocked["reason"]
    monkeypatch.setattr("sdlc_platform.operations.disk", lambda path="/": {"status": "warning"})
    assert live_worker.readiness()["disk_status"] == "warning"
    assert ready["ready"] is True
    assert ready["tracing"]["enabled"] is True
    assert ready["tracing"]["mode"] == "scrubbed"
    assert "lsv2_pt_" not in str(ready)

    trace_obj = {
        "provider": "langsmith",
        "trace_id": "tid-abc",
        "project": "agentic-sdlc-platform",
        "trace_url": "https://smith.langchain.com/r/tid-abc",
        "trace_mode": "scrubbed",
    }
    monkeypatch.setattr(
        api, "list_snapshots", lambda: [{"id": "live-1", "mode": "live", "state": "pr_opened"}]
    )
    monkeypatch.setattr(api, "pr_overlay", lambda s: s)
    monkeypatch.setattr(api, "trace_overlay", lambda s: {**s, "trace": trace_obj})

    fake_handle = MagicMock()
    fake_handle.describe = AsyncMock(
        return_value=SimpleNamespace(status=api.WorkflowExecutionStatus.COMPLETED)
    )
    fake_handle.result = AsyncMock(return_value={"id": "live-1", "mode": "live", "state": "pr_opened"})
    fake_temporal = MagicMock()
    fake_temporal.get_workflow_handle.return_value = fake_handle
    monkeypatch.setattr(api.Client, "connect", AsyncMock(return_value=fake_temporal))

    with TestClient(api.app) as client:
        listed = client.get("/v1/runs")
        assert listed.status_code == 200
        assert listed.json()[0]["trace"] == trace_obj

        detail = client.get("/v1/runs/live-1")
        assert detail.status_code == 200
        assert detail.json()["trace"] == trace_obj


def test_get_run_falls_back_to_terminal_snapshot_when_temporal_history_expired(monkeypatch):
    from temporalio.service import RPCError, RPCStatusCode

    monkeypatch.setenv("SDLC_MODE", "simulation")
    trace_obj = {
        "provider": "langsmith",
        "trace_id": "tid-archived",
        "project": "agentic-sdlc-platform",
        "trace_url": "https://smith.langchain.com/r/tid-archived",
        "trace_mode": "scrubbed",
    }
    snapshots = {
        "live-expired": {"id": "live-expired", "mode": "live", "state": "pr_merged"},
        "live-active": {"id": "live-active", "mode": "live", "state": "planning"},
    }
    monkeypatch.setattr(api, "get_snapshot", lambda rid: snapshots.get(rid))
    monkeypatch.setattr(api, "pr_overlay", lambda s: s)
    monkeypatch.setattr(api, "trace_overlay", lambda s: {**s, "trace": trace_obj})

    fake_handle = MagicMock()
    fake_handle.describe = AsyncMock(side_effect=RPCError("not found", RPCStatusCode.NOT_FOUND, b""))
    fake_temporal = MagicMock()
    fake_temporal.get_workflow_handle.return_value = fake_handle
    monkeypatch.setattr(api.Client, "connect", AsyncMock(return_value=fake_temporal))

    with TestClient(api.app) as client:
        archived = client.get("/v1/runs/live-expired")
        assert archived.status_code == 200
        assert archived.json()["workflow_status"] == "completed"
        assert archived.json()["trace"] == trace_obj

        active = client.get("/v1/runs/live-active")
        assert active.status_code == 404

        missing = client.get("/v1/runs/does-not-exist")
        assert missing.status_code == 404


def test_real_postgres_run_traces_if_configured(monkeypatch):
    url = os.environ.get("TICKET_TEST_DATABASE_URL")
    if not url:
        pytest.skip("TICKET_TEST_DATABASE_URL not set for real PostgreSQL trace storage check")
    monkeypatch.setenv("DATABASE_URL", url)
    storage.migrate()
    storage.save_run_trace(
        "live-pg-1",
        "trace-pg-1",
        "proj-pg",
        "https://smith.langchain.com/r/pg-1",
        "scrubbed",
        "20261209T000000Zpg1",
    )
    row = storage.get_run_trace("live-pg-1")
    assert row["trace_id"] == "trace-pg-1"
    assert storage.get_run_trace_dotted_order("live-pg-1") == "20261209T000000Zpg1"
    assert storage.trace_overlay({"id": "live-pg-1"})["trace"] == row
    assert tracing.safe_trace_url(row["trace_url"]) == row["trace_url"]


def test_run_estimate_requires_complete_pricing(monkeypatch):
    monkeypatch.setattr(api, "pr_overlay", lambda state: state)
    monkeypatch.setattr(api, "trace_overlay", lambda state: state)
    call = {
        "provider": "openai",
        "model": "gpt-5.4",
        "usage": {"input_tokens": 100, "output_tokens": 10, "total_tokens": 110},
    }
    run = {"model_usage": [call], "spent": 1}
    assert api._run_summary(run)["estimated_cost_usd"] > 0
    for change in ({"reserved": 1}, {"discussion_spent": 1}, {"model_usage": [{}]}):
        assert api._run_summary({**run, **change})["estimated_cost_usd"] is None


def test_distinct_run_failure_categories(monkeypatch):
    monkeypatch.setattr(api, "pr_overlay", lambda state: state)
    monkeypatch.setattr(api, "trace_overlay", lambda state: state)
    for message, code in [
        (
            "Implementation output violates the schema, file policy, or required unit tests.",
            "model_schema_or_policy",
        ),
        ("Implementation output violates the schema: files (missing).", "implementation_schema"),
        ("Implementation rejected: Implementation must include new unit tests", "missing_unit_tests"),
        ("Implementation rejected: protected file", "implementation_policy"),
        ("Less than 2 GiB free disk space", "disk_space"),
        (
            "Execution budget cannot cover planning, implementation, tests and both reviews",
            "verification_budget",
        ),
        ("Execution call limit reached after code-review repair; no PR published.", "verification_budget"),
        ("Base changed; create a new run", "base_changed"),
        ("Test-agent response schema rejected: missing", "test_author_schema"),
        ("Test-agent file policy rejected: Existing tests are immutable", "test_author_policy"),
        ("Repair output violates the schema or protected-file policy", "repair_rejected"),
    ]:
        run = {"state": "needs_attention", "events": [{"message": message}]}
        assert api._run_summary(run)["stop_reason"]["code"] == code
    run["verification_failures"] = [{"kind": "unit_tests"}]
    run["stop_code"] = "verification_budget"
    assert api._run_summary(run)["stop_reason"]["code"] == "verification_budget"

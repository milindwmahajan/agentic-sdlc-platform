"""Regression tests for audit findings, with no provider calls."""

import asyncio
from copy import deepcopy
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from sdlc_platform import dispatch
from sdlc_platform.evals.reporting import compute_pareto_summary, estimate_cost_usd, evaluate_gates
from sdlc_platform.evals.runner import load_dataset, run_suite
from sdlc_platform.evals.sandbox_runner import evaluate_implementer_candidate
from sdlc_platform.live import url_policy
from sdlc_platform.storage import connection, migrate
from temporalio.service import RPCError, RPCStatusCode


def test_invalid_python_never_claims_executable_evidence():
    case = load_dataset("implementer_e2e")[0]
    out = deepcopy(case["dry_run_output"])
    out["files"][0]["content"] += "\ndef broken(:\n"
    result = evaluate_implementer_candidate(out, case)["_execution"]
    assert result["status"] == "not_run"
    assert result["acceptance_passed"] is None and result["regression_passed"] is None
    smoke = run_suite("implementer_e2e", mode="dry-run")
    assert evaluate_gates([smoke])["passed"]
    assert not evaluate_gates([smoke])["promotion_ready"]
    assert not evaluate_gates([{**smoke, "mode": "live-local"}])["passed"]


def test_unknown_pricing_is_not_free_or_pareto_optimal():
    assert estimate_cost_usd("openai_compatible/remote", 1000000, 1000000) is None
    assert estimate_cost_usd("unknown/model", 0, 0, 1000000) is None
    assert estimate_cost_usd("local/model", 10, 20, pricing={"local/model": (0, 0)}) == 0
    row = compute_pareto_summary([{"suite": "code_review", "model": "unknown/model", "total": 1}])[0]
    assert row["cost_usd"] is None and row["pareto_optimal"] is None


def test_transport_pins_ip_and_preserves_host_and_tls_name(monkeypatch):
    calls = []
    monkeypatch.setattr(url_policy, "resolve_endpoint", lambda u: (u, "93.184.216.34"))

    class Inner:
        def handle_request(self, r):
            calls.append(r)
            return httpx.Response(200, json={})

        def close(self):
            pass

    transport = url_policy.PinnedEndpointTransport()
    transport.inner.close()
    transport.inner = Inner()
    transport.handle_request(
        httpx.Request("POST", "https://models.example:8443/v1/chat/completions", json={})
    )
    assert calls[0].url.host == "93.184.216.34"
    assert calls[0].headers["host"] == "models.example:8443"
    assert calls[0].extensions["sni_hostname"] == "models.example"

    def reject(u):
        raise url_policy.GateError("Private address")

    monkeypatch.setattr(url_policy, "resolve_endpoint", reject)
    with pytest.raises(url_policy.GateError):
        transport.handle_request(httpx.Request("GET", "https://models.example/v1/models"))
    assert len(calls) == 1
    transport.close()


@pytest.fixture
def db(monkeypatch):
    import os

    url = os.environ.get("TICKET_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Disposable PostgreSQL required")
    monkeypatch.setenv("DATABASE_URL", url)
    migrate()
    with connection() as c:
        c.execute(
            "TRUNCATE live_dispatch_outbox,live_run_slot,repository_run_slots,run_snapshots,backlog_items,backlog_versions"
        )
    return url


def payload():
    return {
        "title": "Safe task",
        "requirement": "Implement behavior",
        "criteria": ["Works"],
        "_request_digest": "digest",
    }


def test_direct_dispatch_intent_and_slot_are_atomic_and_frozen(db):
    assert dispatch.enqueue("one", "digest", payload())
    assert dispatch.enqueue("one", "digest", {**payload(), "title": "New model settings ignored"})
    assert dispatch.get("one")["payload"]["title"] == "Safe task"
    assert not dispatch.enqueue("two", "other", payload())
    assert dispatch.get("two") is None
    with pytest.raises(ValueError):
        dispatch.enqueue("one", "different", payload())
    with connection() as c:
        assert c.execute("SELECT run_id FROM live_run_slot").fetchone() == ("one",)


def test_ambiguous_start_reconciles_same_id_without_second_start(db):
    dispatch.enqueue("one", "digest", payload())

    class Temporal:
        exists = False
        starts = 0

        def get_workflow_handle(self, k):
            assert k == "one"
            return self

        async def describe(self):
            if not self.exists:
                raise RPCError("missing", RPCStatusCode.NOT_FOUND, b"")
            return SimpleNamespace(status=1)

        async def query(self, name):
            return {"request_digest": "digest"}

        async def start_workflow(self, *args, **kwargs):
            assert kwargs["id"] == "one"
            self.starts += 1
            self.exists = True
            raise RuntimeError("Response lost after start")

    t = Temporal()
    asyncio.run(dispatch.dispatch_one(t))
    assert dispatch.get("one")["status"] == "pending"
    with connection() as c:
        c.execute("UPDATE live_dispatch_outbox SET lease_until=NULL")
    asyncio.run(dispatch.dispatch_one(t))
    assert t.starts == 1 and dispatch.get("one")["status"] == "started"


def test_backlog_cursor_reaches_old_items_and_search_is_server_side(db):
    from psycopg.types.json import Jsonb
    from sdlc_platform.backlog import store

    with connection() as c:
        for i in range(205):
            value = {
                "id": str(uuid4()),
                "repository": "example/task-tracker-pilot",
                "revision": 1,
                "state": "draft",
                "updated_at": f"2026-12-10T00:00:{i:03d}",
                "draft": {
                    "title": f"Ticket {i:03d}",
                    "requirement": "A scoped feature",
                    "acceptance_criteria": ["Works"],
                    "out_of_scope": "",
                    "dependencies": "",
                    "constraints": "",
                    "questions": [],
                    "blocked_by": [],
                },
            }
            c.execute("INSERT INTO backlog_items(id,payload) VALUES(%s,%s)", (value["id"], Jsonb(value)))
    first = store.listing()
    second = store.listing(cursor=first["page"]["next_cursor"])
    assert first["page"]["total"] == 205 and len(first["items"]) == 200
    assert len(second["items"]) == 5 and not second["page"]["has_more"]
    assert not {i["id"] for i in first["items"]} & {i["id"] for i in second["items"]}
    assert store.listing(query="Ticket 000")["page"]["total"] == 1
    with pytest.raises(store.Conflict):
        store.listing(query="different", cursor=first["page"]["next_cursor"])


def test_dispatch_connection_failure_collision_and_profile_change(db, monkeypatch):
    from sdlc_platform.live.policy import GateError
    from sdlc_platform.repositories import context
    from temporalio.exceptions import WorkflowAlreadyStartedError

    class Client:
        mode = "connection"

        def get_workflow_handle(self, key):
            return self

        async def describe(self):
            raise RPCError(
                "unavailable" if self.mode == "connection" else "missing",
                RPCStatusCode.UNAVAILABLE if self.mode == "connection" else RPCStatusCode.NOT_FOUND,
                b"",
            )

        async def start_workflow(self, *args, **kwargs):
            raise WorkflowAlreadyStartedError(kwargs["id"], "LiveWorkflow")

    t = Client()
    dispatch.enqueue("pending", "digest", payload())
    asyncio.run(dispatch.dispatch_one(t))
    assert dispatch.get("pending")["status"] == "pending"

    def release_lease():
        with connection() as c:
            c.execute("UPDATE live_dispatch_outbox SET lease_until=NULL")

    release_lease()
    t.mode = "collision"
    asyncio.run(dispatch.dispatch_one(t))
    assert dispatch.get("pending")["reason"] == "Workflow exists; verifying request identity"
    release_lease()

    def invalid():
        raise GateError("Repository disabled")

    monkeypatch.setattr(context, "require_ready", invalid)
    asyncio.run(dispatch.dispatch_one(t))
    assert dispatch.get("pending")["status"] == "blocked"
    from sdlc_platform.storage import get_snapshot

    assert get_snapshot("pending")["events"][-1]["message"] == "Repository disabled"
    with connection() as c:
        assert c.execute("SELECT count(*) FROM live_run_slot").fetchone()[0] == 0
        assert (
            c.execute("SELECT payload->>'state' FROM run_snapshots WHERE id='pending'").fetchone()[0]
            == "needs_attention"
        )


def test_backlog_deeplink_scoping_and_invalid_cursor(db):
    import base64
    import json

    from sdlc_platform.backlog import routes, store
    from sdlc_platform.backlog.models import Draft
    from sdlc_platform.repositories.context import scope

    item = store.create(
        Draft(
            title="Find an older ticket",
            requirement="Provide a stable deep link",
            acceptance_criteria=["Older tickets can be opened"],
        ).model_dump(),
        "org/one",
    )
    with scope({"repository": "org/one"}):
        found = asyncio.run(routes.get_item(item["id"]))
        assert found["id"] == item["id"] and found["readiness"]["ready"]
        cursor = base64.urlsafe_b64encode(
            json.dumps({"repository": "org/one", "query": "", "time": 123, "id": "bad"}).encode()
        ).decode()
        with pytest.raises(store.Conflict):
            store.listing(cursor=cursor)
        with pytest.raises(store.Conflict):
            store.listing(limit=201)
    with scope({"repository": "org/two"}):
        with pytest.raises(Exception) as exc:
            asyncio.run(routes.get_item(item["id"]))
        assert exc.value.status_code == 409


def test_invalid_pricing_is_unknown():
    assert estimate_cost_usd("local/model", 10, 20, pricing={"local/model": (-1, 2)}) is None
    assert estimate_cost_usd("local/model", 10, 20, pricing={"local/model": (float("nan"), 2)}) is None


def test_direct_api_retries_and_concurrent_input_conflicts(db, monkeypatch):
    from fastapi import HTTPException
    from sdlc_platform import api
    from sdlc_platform.domain import digest

    monkeypatch.setenv("SDLC_MODE", "hybrid")
    monkeypatch.setattr(api, "require_ready", lambda: None)
    monkeypatch.setattr(api, "get_model_profile", lambda: {"selection": {}})
    monkeypatch.setattr(api, "selected_config", lambda *a: {"roles": {}})
    monkeypatch.setattr(api, "_effective_live_state", lambda x: x)
    state = {"ready": False, "reason": "Worker unavailable"}

    async def status():
        return state

    monkeypatch.setattr(api, "live_status", status)

    async def send(*a):
        pass

    monkeypatch.setattr(dispatch, "dispatch_one", send)
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(temporal=None)))
    body = api.LiveRequirement(
        title="Reliable dispatch",
        requirement="Persist work before submitting it",
        criteria=["No duplicate workflow"],
    )
    key = uuid4()

    def call():
        return asyncio.run(api.create_live(body, request, key))

    with pytest.raises(HTTPException) as e:
        call()
    assert e.value.status_code == 503
    state["ready"] = True
    result = call()
    assert result["dispatch_status"] == "pending"
    assert call()["id"] == result["id"]
    # A snapshot loss must not lose the frozen outbox or allow another start.
    with connection() as c:
        c.execute("DELETE FROM run_snapshots")
    assert call()["dispatch_status"] == "pending"
    data = body.model_dump(exclude={"merge_mode", "plan_approval_mode", "model_selection"})
    from sdlc_platform.storage import save_snapshot

    save_snapshot(
        {"id": result["id"], "revision": 0, "request_digest": digest(data), "mode": "live", "state": "queued"}
    )
    dispatch.finish(result["id"], "conflict", "Identity mismatch")
    with pytest.raises(HTTPException) as e:
        call()
    assert e.value.status_code == 409
    with connection() as c:
        c.execute("TRUNCATE run_snapshots,live_dispatch_outbox,live_run_slot")

    def conflicting(*a):
        raise ValueError("Concurrent different input")

    monkeypatch.setattr(dispatch, "enqueue", conflicting)
    with pytest.raises(HTTPException) as e:
        call()
    assert e.value.status_code == 409


def test_provider_configuration_refusal(monkeypatch):
    from fastapi import HTTPException
    from sdlc_platform.api import selected_config

    with pytest.raises(HTTPException) as e:
        selected_config({"ready": False, "reason": "Not ready"}, {})
    assert e.value.status_code == 503
    from sdlc_platform import api
    from sdlc_platform.live.policy import GateError

    def reject(*args):
        raise GateError("Unknown configured model")

    monkeypatch.setattr(api, "resolve_selection", reject)
    with pytest.raises(HTTPException) as e:
        selected_config(
            {"ready": True, "model_catalog": {"options": []}, "model_config": {}}, {"planner": "missing"}
        )
    assert e.value.status_code == 422


def test_operations_uses_selected_repository_policy(monkeypatch):
    from fastapi.testclient import TestClient
    from sdlc_platform import api, operations
    from sdlc_platform.repositories.context import current

    monkeypatch.setenv("SDLC_AUTH_MODE", "local")
    monkeypatch.setattr(
        api,
        "repository_execution",
        lambda slug: {
            "repository": slug,
            "plan_approval_mode": "auto_when_clear" if slug == "org/auto" else "manual",
        },
    )

    async def health(client):
        profile = current.get()
        return {"repository": profile["repository"], "policy": profile["plan_approval_mode"]}

    monkeypatch.setattr(operations, "health", health)
    api.app.state.temporal = None
    client = TestClient(api.app)
    assert (
        client.get("/v1/operations", headers={"x-sdlc-repository": "org/auto"}).json()["policy"]
        == "auto_when_clear"
    )
    assert (
        client.get("/v1/operations", headers={"x-sdlc-repository": "org/manual"}).json()["policy"] == "manual"
    )

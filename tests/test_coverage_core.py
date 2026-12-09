"""Wave 1 coverage suite: simulation engine, core domain, retrieval, auth/audit, analytics, and stores."""

from __future__ import annotations

import asyncio
import os
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock

import psycopg
import pytest
from fastapi import HTTPException
from sdlc_platform import (
    activities as sim_activities,
)
from sdlc_platform import (
    analytics,
    audit,
    auth,
    domain,
    embeddings,
    operations,
    retrieval,
    storage,
    worker_health,
)
from sdlc_platform import (
    worker as sim_worker,
)
from sdlc_platform import (
    workflow as sim_workflow,
)
from sdlc_platform.live.policy import GateError
from sdlc_platform.repositories import context as repo_context
from sdlc_platform.repositories import store as repo_store


def _with_temp_db(monkeypatch: pytest.MonkeyPatch) -> str:
    url = os.environ.get("TICKET_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Requires TICKET_TEST_DATABASE_URL")
    monkeypatch.setenv("DATABASE_URL", url)
    storage.migrate()
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute(
            "TRUNCATE diagnostic_events, run_snapshots, governance_events, context_chunks, "
            "context_indexes, embedding_requests, operator_sessions, operator_login_limits, "
            "pr_observations, repositories RESTART IDENTITY CASCADE"
        )
    return url


def test_simulation_activities_worker_and_health(monkeypatch: pytest.MonkeyPatch) -> None:
    saved: list[dict] = []
    monkeypatch.setattr(sim_activities, "save_snapshot", saved.append)
    asyncio.run(sim_activities.persist({"id": "sim-1"}))
    assert saved == [{"id": "sim-1"}]

    assert (
        asyncio.run(
            sim_activities.simulated_check(
                {
                    "kind": "regression_tests",
                    "scenario": "repair",
                    "cycle": 0,
                    "candidate": "c",
                    "generation": 1,
                }
            )
        )["status"]
        == "failed"
    )
    assert (
        asyncio.run(
            sim_activities.simulated_check(
                {
                    "kind": "security_review",
                    "scenario": "blocked",
                    "cycle": 0,
                    "candidate": "c",
                    "generation": 1,
                }
            )
        )["status"]
        == "failed"
    )
    assert (
        asyncio.run(
            sim_activities.simulated_check(
                {
                    "kind": "unit_tests",
                    "scenario": "empty_tests",
                    "cycle": 0,
                    "candidate": "c",
                    "generation": 1,
                }
            )
        )["tests"]
        == 0
    )

    class FakeWorker:
        def __init__(self, client, **kwargs):
            self.kwargs = kwargs

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

    class StopWait:
        async def wait(self):
            return None

    async def fake_connect(addr):
        return SimpleNamespace(
            workflow_service=SimpleNamespace(
                describe_task_queue=lambda req: asyncio.sleep(0, result=SimpleNamespace(pollers=["p1"]))
            )
        )

    monkeypatch.setattr(sim_worker.Client, "connect", staticmethod(fake_connect))
    monkeypatch.setattr(sim_worker, "Worker", FakeWorker)
    monkeypatch.setattr(sim_worker.asyncio, "Event", StopWait)
    asyncio.run(sim_worker.main())

    monkeypatch.setattr(worker_health.Client, "connect", staticmethod(fake_connect))
    asyncio.run(worker_health.main())

    async def empty_pollers(addr):
        return SimpleNamespace(
            workflow_service=SimpleNamespace(
                describe_task_queue=lambda req: asyncio.sleep(0, result=SimpleNamespace(pollers=[]))
            )
        )

    monkeypatch.setattr(worker_health.Client, "connect", staticmethod(empty_pollers))
    with pytest.raises(RuntimeError, match="No task queue poller"):
        asyncio.run(worker_health.main())


def test_simulation_workflow_paths_including_repair_budget_stale_and_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
    monkeypatch.setattr(sim_workflow.workflow, "now", lambda: now)
    monkeypatch.setattr(sim_workflow.workflow, "info", lambda: SimpleNamespace(workflow_id="sim-wf-1"))
    monkeypatch.setattr(sim_workflow.workflow, "all_handlers_finished", lambda: True)
    monkeypatch.setattr(sim_workflow.workflow, "sleep", lambda secs: asyncio.sleep(0))

    async def happy_run() -> dict:
        wf = sim_workflow.SimulationWorkflow()
        assert wf.snapshot() == {}
        cycle = {"calls": 0}

        async def fake_exec(name, payload, **kw):
            if name == "persist":
                return None
            cycle["calls"] += 1
            return {
                "kind": payload["kind"],
                "candidate": payload["candidate"],
                "generation": payload["generation"],
                "status": "failed"
                if payload["cycle"] == 0 and payload["kind"] == "regression_tests"
                else "passed",
                "tests": 4,
            }

        async def fake_wait(cond, timeout=None):
            if cond():
                return
            state = wf.s["state"]
            if state == "awaiting_plan_approval":
                res = await wf.act(
                    {
                        "action": "approve_plan",
                        "command_id": "cmd-approve",
                        "expected_revision": wf.s["revision"],
                        "plan_digest": wf.s["plan_digest"],
                    }
                )
                assert res["status"] == "applied"
            elif state == "ready_for_review":
                rej = await wf.act(
                    {
                        "action": "unknown",
                        "command_id": "cmd-bad",
                        "expected_revision": wf.s["revision"],
                    }
                )
                assert rej["status"] == "rejected"
                await wf.act(
                    {
                        "action": "accept_review",
                        "command_id": "cmd-review",
                        "expected_revision": wf.s["revision"],
                        "candidate": wf.s["candidate"],
                    }
                )

        monkeypatch.setattr(sim_workflow.workflow, "execute_activity", fake_exec)
        monkeypatch.setattr(sim_workflow.workflow, "wait_condition", fake_wait)
        return await wf.run(
            {
                "title": "Sim API",
                "requirement": "Build API",
                "criteria": ["AC-1"],
                "scenario": "repair",
                "budget": 50,
            }
        )

    final_state = asyncio.run(happy_run())
    assert final_state["state"] == "reviewed"

    # Cover low-budget branches, needs_attention/blocked branch, timeout expiration, and stale-generation branches
    async def edge_runs() -> None:
        # 1) Budget < 2 on queued -> needs_attention then timeout -> expired
        wf_low = sim_workflow.SimulationWorkflow()

        async def exec_noop(name, payload, **kw):
            return {
                "kind": payload.get("kind"),
                "candidate": payload.get("candidate"),
                "generation": 1,
                "status": "failed",
            }

        async def wait_expire(cond, timeout=None):
            if cond():
                return
            if wf_low.s["state"] == "awaiting_plan_approval":
                await wf_low.act(
                    {
                        "action": "approve_plan",
                        "command_id": "c1",
                        "expected_revision": wf_low.s["revision"],
                        "plan_digest": wf_low.s["plan_digest"],
                    }
                )
            else:
                raise TimeoutError

        monkeypatch.setattr(sim_workflow.workflow, "execute_activity", exec_noop)
        monkeypatch.setattr(sim_workflow.workflow, "wait_condition", wait_expire)
        res_low = await wf_low.run(
            {"title": "Sim Low", "requirement": "Low", "criteria": ["A"], "scenario": "happy", "budget": 1}
        )
        assert res_low["state"] == "expired"

        # 2) Budget = 4 (enough for queued(2), insufficient for verifying(4))
        wf_vlow = sim_workflow.SimulationWorkflow()

        async def wait_vlow(cond, timeout=None):
            if cond():
                return
            if wf_vlow.s["state"] == "awaiting_plan_approval":
                await wf_vlow.act(
                    {
                        "action": "approve_plan",
                        "command_id": "c1",
                        "expected_revision": wf_vlow.s["revision"],
                        "plan_digest": wf_vlow.s["plan_digest"],
                    }
                )
            else:
                await wf_vlow.act(
                    {"action": "cancel", "command_id": "c2", "expected_revision": wf_vlow.s["revision"]}
                )

        monkeypatch.setattr(sim_workflow.workflow, "wait_condition", wait_vlow)
        res_vlow = await wf_vlow.run(
            {"title": "Sim VLow", "requirement": "VLow", "criteria": ["A"], "scenario": "happy", "budget": 4}
        )
        assert res_vlow["state"] == "cancelled"

        # 3) Failed verifying (non-repair scenario) -> needs_attention
        wf_fail = sim_workflow.SimulationWorkflow()

        async def wait_fail(cond, timeout=None):
            if cond():
                return
            if wf_fail.s["state"] == "awaiting_plan_approval":
                await wf_fail.act(
                    {
                        "action": "approve_plan",
                        "command_id": "c1",
                        "expected_revision": wf_fail.s["revision"],
                        "plan_digest": wf_fail.s["plan_digest"],
                    }
                )
            else:
                await wf_fail.act(
                    {"action": "cancel", "command_id": "c2", "expected_revision": wf_fail.s["revision"]}
                )

        monkeypatch.setattr(sim_workflow.workflow, "wait_condition", wait_fail)
        res_fail = await wf_fail.run(
            {
                "title": "Sim Fail",
                "requirement": "Fail",
                "criteria": ["A"],
                "scenario": "blocked",
                "budget": 20,
            }
        )
        assert res_fail["state"] == "cancelled"

        # 4) Stale generation during sleep in queued, verifying, and repairing
        wf_stale = sim_workflow.SimulationWorkflow()
        sleep_calls = {"n": 0}

        async def bump_sleep(secs):
            sleep_calls["n"] += 1
            if sleep_calls["n"] == 1:
                wf_stale.s["generation"] += 99
                wf_stale.s["state"] = "queued"
            elif sleep_calls["n"] == 2:
                # Stale inside verifying after simulate_check gather
                wf_stale.s["state"] = "cancelled"
            elif sleep_calls["n"] == 3:
                wf_stale.s["generation"] += 99
                wf_stale.s["state"] = "repairing"
                wf_stale.s["scenario"] = "repair"
                wf_stale.s["cycle"] = 0

        async def wait_stale(cond, timeout=None):
            if cond():
                return
            await wf_stale.act(
                {
                    "action": "approve_plan",
                    "command_id": "c1",
                    "expected_revision": wf_stale.s["revision"],
                    "plan_digest": wf_stale.s["plan_digest"],
                }
            )

        async def stale_exec(name, payload, **kw):
            if name == "simulated_check" and payload.get("kind") == "unit_tests":
                wf_stale.s["generation"] += 99
            return {
                "kind": payload.get("kind"),
                "candidate": payload.get("candidate"),
                "generation": 1,
                "status": "passed",
            }

        monkeypatch.setattr(sim_workflow.workflow, "execute_activity", stale_exec)
        monkeypatch.setattr(sim_workflow.workflow, "sleep", bump_sleep)
        monkeypatch.setattr(sim_workflow.workflow, "wait_condition", wait_stale)
        # Seed cycle 1 directly into queued->verifying to hit verifying stale return, then repairing->cancelled
        wf_v_stale = sim_workflow.SimulationWorkflow()

        async def v_exec(name, payload, **kw):
            if name == "simulated_check":
                wf_v_stale.s["generation"] += 1
                wf_v_stale.s["state"] = "cancelled"
            return {
                "kind": payload.get("kind"),
                "candidate": payload.get("candidate"),
                "generation": 1,
                "status": "passed",
            }

        async def v_sleep(secs):
            return None

        async def v_wait(cond, timeout=None):
            if cond():
                return
            await wf_v_stale.act(
                {
                    "action": "approve_plan",
                    "command_id": "v1",
                    "expected_revision": wf_v_stale.s["revision"],
                    "plan_digest": wf_v_stale.s["plan_digest"],
                }
            )

        monkeypatch.setattr(sim_workflow.workflow, "sleep", v_sleep)
        monkeypatch.setattr(sim_workflow.workflow, "wait_condition", v_wait)
        monkeypatch.setattr(sim_workflow.workflow, "execute_activity", v_exec)
        assert (
            await wf_v_stale.run(
                {"title": "VStale", "requirement": "R", "criteria": ["A"], "scenario": "happy", "budget": 50}
            )
        )["state"] == "cancelled"

        monkeypatch.setattr(sim_workflow.workflow, "sleep", bump_sleep)
        monkeypatch.setattr(sim_workflow.workflow, "wait_condition", wait_stale)
        monkeypatch.setattr(sim_workflow.workflow, "execute_activity", exec_noop)
        res_stale = await wf_stale.run(
            {
                "title": "Sim Stale",
                "requirement": "Stale",
                "criteria": ["A"],
                "scenario": "happy",
                "budget": 50,
            }
        )
        assert res_stale["state"] == "cancelled"

    asyncio.run(edge_runs())


def test_domain_operations_embeddings_retrieval_audit_auth_analytics_and_repo_stores(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ts = "2026-12-08T00:00:00Z"
    # domain.py missing branches: >=100 command limit, >=10 revision limit, accept_review wrong state, unsupported action
    s = domain.new_state(
        "sim-d",
        {"title": "Dom", "requirement": "Req", "criteria": ["C1"], "scenario": "happy", "budget": 20},
    )
    s["commands"] = {f"k{i}": {"digest": "d", "result": {}} for i in range(100)}
    with pytest.raises(domain.Conflict, match="command limit"):
        domain.command(s, {"command_id": "k100", "expected_revision": 0, "action": "cancel"}, ts)

    s["commands"] = {}
    s["generation"] = 10
    with pytest.raises(domain.Conflict, match="Revision limit"):
        domain.command(s, {"command_id": "r1", "expected_revision": 0, "action": "revise"}, ts)

    s["generation"] = 1
    with pytest.raises(domain.Conflict, match="Unsupported action"):
        domain.command(s, {"command_id": "u1", "expected_revision": 0, "action": "bogus"}, ts)

    with pytest.raises(domain.Conflict, match="Review does not match"):
        domain.command(s, {"command_id": "a1", "expected_revision": 0, "action": "accept_review"}, ts)

    # operations.py disk warning + temporal check_health exception
    emitted: list[str] = []
    monkeypatch.setattr("sdlc_platform.live.diagnostics.emit", lambda ev, **kw: emitted.append(ev))
    monkeypatch.setattr(
        operations.shutil,
        "disk_usage",
        lambda path: SimpleNamespace(total=100 * 1024**3, free=3 * 1024**3),
    )
    warn_val = operations.require_disk("/")
    assert warn_val["status"] == "warning" and "disk_space_warning" in emitted

    class BrokenTemporal:
        service_client = SimpleNamespace(check_health=MagicMock(side_effect=RuntimeError("down")))

    with monkeypatch.context() as patched_ops:
        patched_ops.setattr(operations, "database", lambda: {"status": "ok"})
        patched_ops.setattr(operations, "runner_health", lambda: {"ready": True, "tracing": {"mode": "off"}})
        patched_ops.setattr(operations, "watcher", lambda: {"healthy": True})
        patched_ops.setattr(operations, "disk", lambda: {"status": "ok"})
        health_res = asyncio.run(operations.health(BrokenTemporal()))
    assert health_res["temporal"] == {"status": "unavailable"}

    # DB-backed edge lines in retrieval, operations, embeddings, audit, auth, analytics, and repositories
    url = _with_temp_db(monkeypatch)
    del url

    assert operations.database()["status"] == "ok"

    # retrieval.py README without .md suffix, ignored binary suffix, Python SyntaxError, TS symbol, disabled retrieval
    assert retrieval.chunks({"image.png": "raw"}) == []
    res_readme = retrieval.chunks(
        {"README": "project readme", "bad.py": "def broken(:\n", "app.ts": "export function runApp() {}\n"}
    )
    assert any(row[0] == "README" for row in res_readme)
    assert any(row[0] == "app.ts" and row[1] == "runApp" for row in res_readme)
    legacy_src, legacy_meta = retrieval.context_source(
        {"files": {"a.py": "x=1", "uv.lock": "lock"}, "base": {"sha": "a" * 40}}
    )
    assert legacy_src == {"a.py": "x=1"} and legacy_meta is None
    with pytest.raises(GateError, match="limit"):
        retrieval.search("o/r", "a" * 40, {"README": "x"}, "readme", limit=0)
    with pytest.raises(GateError, match="budget"):
        retrieval.context_source(
            {
                "retrieval_enabled": True,
                "profile": {"repository": "o/r"},
                "base": {"sha": "a" * 40},
                "files": {"big.txt": "x" * 220001},
                "retrieval_required_paths": ["big.txt"],
                "requirement": "req",
                "criteria": ["c1"],
            }
        )

    # embeddings.py invalid shape branch + rerank cosine sorting
    monkeypatch.setenv("SDLC_PAID_EMBEDDINGS", "1")
    monkeypatch.setenv("LIVE_OPENAI_API_KEY", "sk-" + "e" * 20)

    class BadShapeClient:
        def __init__(self, *a, **kw):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def post(self, *a, **kw):
            return SimpleNamespace(
                is_error=False,
                raise_for_status=lambda: None,
                json=lambda: {"data": [{"index": 0, "embedding": [1.0]}]},
            )

    monkeypatch.setattr(embeddings.httpx, "Client", BadShapeClient)
    assert embeddings.cached_vectors(["hello"]) is None

    vec_a = [1.0] + [0.0] * 127
    vec_b = [0.0, 1.0] + [0.0] * 126
    monkeypatch.setattr(embeddings, "cached_vectors", lambda texts: [vec_a, vec_b, vec_a])
    reranked = embeddings.rerank("q", [{"path": "b.py", "content": "b"}, {"path": "a.py", "content": "a"}])
    assert reranked[0]["path"] == "a.py"

    # auth.py login disabled in local mode
    monkeypatch.setenv("SDLC_AUTH_MODE", "local")
    with pytest.raises(HTTPException) as auth_exc:
        auth.login(auth.Login(token="x"), None, None)  # type: ignore[arg-type]
    assert auth_exc.value.status_code == 409

    # audit.py PR observation, epic/backlog linkage, verification markdown lines, fence collision
    backticks_6 = "`" * 6
    storage.save_snapshot(
        {
            "id": "run-audit-1",
            "revision": 1,
            "mode": "live",
            "state": "pr_opened",
            "repository": "example/task-tracker-pilot",
            "backlog_item_id": "item-a1",
            "approved_revision": 1,
            "title": "Audit",
            "requirement": f"Contains prefix {backticks_6} suffix",
            "evidence": [
                {"kind": "unit_tests", "status": "passed", "tests": 1, "candidate": "c1", "summary": "ok"}
            ],
        }
    )
    with storage.connection() as conn:
        conn.execute(
            "INSERT INTO pr_observations(run_id, payload) VALUES (%s, %s)",
            ("run-audit-1", psycopg.types.json.Jsonb({"state": "pr_opened", "merge_commit_sha": None})),
        )
        conn.execute(
            "INSERT INTO backlog_items(id, payload) VALUES (%s, %s) ON CONFLICT DO NOTHING",
            ("item-a1", psycopg.types.json.Jsonb({"id": "item-a1"})),
        )
        conn.execute(
            "INSERT INTO backlog_versions(item_id, revision, payload) VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
            ("item-a1", 1, psycopg.types.json.Jsonb({"epic_id": "epic-a1", "epic_revision": 1})),
        )
        conn.execute(
            "INSERT INTO epics(id, payload) VALUES (%s, %s) ON CONFLICT DO NOTHING",
            ("epic-a1", psycopg.types.json.Jsonb({"id": "epic-a1"})),
        )
        conn.execute(
            "INSERT INTO epic_versions(id, revision, payload) VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
            ("epic-a1", 1, psycopg.types.json.Jsonb({"id": "epic-a1", "goal": "Enterprise"})),
        )
    md_resp = audit.markdown_bundle("run-audit-1")
    assert b"unit\\_tests" in md_resp.body
    assert b"`````````json" in md_resp.body or b"```````json" in md_resp.body

    # analytics.py recovery_run_id + pr_lifecycle + unmapped event state + conflict/stale_base branch
    with storage.connection() as conn:
        conn.execute(
            "INSERT INTO pr_recoveries(parent_id, head, base, run_id, request) VALUES (%s, %s, %s, %s, %s) ON CONFLICT DO NOTHING",
            ("run-audit-1", "head-1", "deadbeef", "run-rec-1", psycopg.types.json.Jsonb({})),
        )
    storage.save_snapshot(
        {
            "id": "run-rec-1",
            "revision": 1,
            "mode": "live",
            "state": "pr_conflicted",
            "repository": "example/task-tracker-pilot",
            "events": [
                {"state": "merged", "timestamp": datetime.now(UTC).isoformat()},
                {"state": "planning", "timestamp": datetime.now(UTC).isoformat()},
            ],
        }
    )
    runs_q, tickets_q, _ = analytics.source("active")
    assert any(r.get("recovery_run_id") == "run-rec-1" for r in runs_q)
    summ = analytics.summarize(
        runs_q,
        tickets_q,
        mode="live",
        window="all",
        now=datetime.now(UTC) + timedelta(minutes=1),
    )
    assert summ["window"] == "all"

    # repositories/store.py + repositories/context.py (including schema < 9 slot backfill branch)
    with storage.connection() as conn:
        conn.execute("DELETE FROM schema_versions WHERE version=9")
        repo_store.migrate(conn)
    with pytest.raises(GateError, match="not onboarded"):
        repo_store.get("no/repo")
    with pytest.raises(GateError, match="Repository changed"):
        repo_store.disable("no/repo", 1)
    with repo_context.for_slug("example/task-tracker-pilot", ready=True):
        assert repo_context.require_ready()["repository"] == "example/task-tracker-pilot"
    with (
        repo_context.scope({"repository": "example/task-tracker-pilot", "registry_revision": 999}),
        pytest.raises(GateError, match="Repository profile changed"),
    ):
        repo_context.require_ready()

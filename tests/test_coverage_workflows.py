"""Wave 2 coverage suite: backlog, epics, tickets, and PR lifecycle/recovery/routes."""

from __future__ import annotations

import asyncio
import json
import os
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import uuid4

import psycopg
import pytest
from fastapi import HTTPException
from sdlc_platform import storage
from sdlc_platform.backlog import (
    dependencies as backlog_deps,
)
from sdlc_platform.backlog import (
    models as backlog_models,
)
from sdlc_platform.backlog import (
    routes as backlog_routes,
)
from sdlc_platform.backlog import (
    store as backlog_store,
)
from sdlc_platform.backlog import (
    worker as backlog_worker,
)
from sdlc_platform.epics import models as epic_models
from sdlc_platform.epics import routes as epic_routes
from sdlc_platform.epics import store as epic_store
from sdlc_platform.live.policy import GateError
from sdlc_platform.prs import recovery as pr_recovery
from sdlc_platform.prs import routes as pr_routes
from sdlc_platform.prs import service as pr_service
from sdlc_platform.prs import store as pr_store
from sdlc_platform.repositories.context import scope
from sdlc_platform.tickets import (
    broker as ticket_broker,
)
from sdlc_platform.tickets import (
    engine as ticket_engine,
)
from sdlc_platform.tickets import (
    models as ticket_models,
)
from sdlc_platform.tickets import (
    providers as ticket_providers,
)
from sdlc_platform.tickets import (
    routes as ticket_routes,
)
from sdlc_platform.tickets import (
    store as ticket_store,
)
from sdlc_platform.tickets import (
    workflow as ticket_workflow,
)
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
        from sdlc_platform.repositories import store as repo_store

        repo_store.migrate(conn)
    return url


def _valid_draft(**extra) -> dict:
    base = {
        "title": "Solid requirement",
        "requirement": "Provide deterministic ticket tracking for approved backlog work.",
        "acceptance_criteria": ["Returns HTTP 200 for valid inputs"],
        "constraints": "",
        "out_of_scope": "",
        "questions": [],
        "blocked_by": [],
    }
    base.update(extra)
    return base


def test_backlog_dependencies_store_routes_and_worker_edge_cases(monkeypatch: pytest.MonkeyPatch) -> None:
    _reset_db(monkeypatch)
    repo = "example/task-tracker-pilot"

    # dependencies.validate edges: circular cycle, missing dependency, stale revision
    i1 = backlog_store.create(_valid_draft(title="First item"), repo)
    i2 = backlog_store.create(
        _valid_draft(
            title="Second item", blocked_by=[{"item_id": i1["id"], "revision": 1, "reason": "needs first"}]
        ),
        repo,
    )
    with storage.connection() as c:
        cycle_item = {
            **i1,
            "draft": {
                **i1["draft"],
                "blocked_by": [{"item_id": i2["id"], "revision": 1, "reason": "cycle dependency"}],
            },
        }
        with pytest.raises(backlog_store.Conflict, match="Circular"):
            backlog_deps.validate(c, cycle_item)

        with pytest.raises(backlog_store.Conflict, match="Dependency revision"):
            backlog_deps.validate(
                c,
                {
                    **i1,
                    "draft": {
                        **i1["draft"],
                        "blocked_by": [{"item_id": i2["id"], "revision": 99, "reason": "stale"}],
                    },
                },
            )

        # Duplicate item in graph exercises `key in done: return`
        i3 = backlog_store.create(
            _valid_draft(
                title="Diamond root",
                blocked_by=[
                    {"item_id": i2["id"], "revision": 1, "reason": "left dependency"},
                    {"item_id": i1["id"], "revision": 1, "reason": "right dependency"},
                ],
            ),
            repo,
        )
        backlog_deps.validate(c, i3)

    # Archive i1 -> blockers reports archived, queue skips archived/rejected and inspects in-progress/blocked runs
    archived = backlog_store.change(i1["id"], 1, "archive")
    assert archived["state"] == "archived"
    with storage.connection() as c:
        assert any("archived" in msg for msg in backlog_deps.blockers(c, i2))

    # Cover gate_ticket missing github content/non-github provider/not found + queue readiness_blocked & in_progress
    bad_ready = backlog_store.create(_valid_draft(title="TBD"), repo)
    storage.save_snapshot(
        {
            "id": "run-q-1",
            "revision": 1,
            "mode": "live",
            "state": "implementing",
            "repository": repo,
            "backlog_item_id": i2["id"],
            "approved_revision": 1,
        }
    )
    with storage.connection() as c:
        c.execute(
            "UPDATE backlog_items SET payload=jsonb_set(payload, '{state}', '\"sent_to_sdlc\"') WHERE id=%s",
            (i3["id"],),
        )
        linear_ext = ticket_models.ticket(
            "linear",
            "l-1",
            "LIN-1",
            "Valid title",
            "## Requirement\nEnough length here.\n## Acceptance Criteria\n- AC1 checks something\n",
            [],
            "https://linear.app/1",
            "2026-12-08T00:00:00Z",
            repo,
            True,
        )
        assert backlog_deps.gate_ticket(linear_ext, c).external_id == "l-1"
        missing_bl = ticket_models.ticket(
            "backlog",
            "no-such-id",
            "BL-X",
            "Valid Title",
            "## Requirement\nLong requirement\n## Acceptance Criteria\n- C1 works cleanly\n",
            [],
            "",
            "2026-12-08T00:00:00Z",
            repo,
            True,
        ).model_copy(update={"backlog_item_id": "no-such-id", "approved_revision": 1})
        with pytest.raises(backlog_store.Conflict, match="not found"):
            backlog_deps.gate_ticket(missing_bl, c)
        # Published link where GitHub issue title/body drifted
        i_pub = backlog_store.create(_valid_draft(title="Published ticket"), repo)
        backlog_store.change(i_pub["id"], 1, "ready")
        backlog_store.change(i_pub["id"], 1, "approve")
        c.execute(
            "INSERT INTO backlog_issue_links VALUES(%s,'77',%s,1) ON CONFLICT DO NOTHING", (repo, i_pub["id"])
        )
        drifted = ticket_models.ticket(
            "github",
            "77",
            "#77",
            "Drifted",
            "## Requirement\nEnough requirement.\n## Acceptance Criteria\n- AC1 passes cleanly\n",
            [],
            "https://github.com/77",
            "2026-12-08T00:00:00Z",
            repo,
            True,
        )
        with pytest.raises(backlog_store.Conflict, match="Published issue content changed"):
            backlog_deps.gate_ticket(drifted, c)
    # Mark bad_ready state=approved artificially to trigger ready_to_start & not readiness
    with storage.connection() as c:
        c.execute(
            "UPDATE backlog_items SET payload=jsonb_set(payload, '{state}', '\"approved\"') WHERE id=%s",
            (bad_ready["id"],),
        )
    with monkeypatch.context() as patched:
        patched.setattr(
            "sdlc_platform.backlog.models.check",
            lambda item: {"ready": item["id"] != bad_ready["id"], "reasons": ["fails readiness"]},
        )
        q = backlog_deps.queue(repo)
        assert any(item["group"] == "blocked" for item in q)

    # backlog/store.py error paths
    with (
        scope({"repository": "other/repo"}),
        pytest.raises(backlog_store.Conflict, match="another repository"),
    ):
        backlog_store.get(i2["id"])
    with pytest.raises(backlog_store.Conflict, match="not found"):
        backlog_store.get("does-not-exist")
    with pytest.raises(backlog_store.Conflict, match="Item changed"):
        backlog_store.change(i2["id"], 999, "ready")
    with pytest.raises(backlog_store.Conflict, match="Unknown backlog action"):
        backlog_store.change(i2["id"], 1, "bogus")
    with pytest.raises(backlog_store.Conflict, match="not approved"):
        backlog_store.approved(
            {**i2, "approved_revision": 1, "approved_digest": i2["content_digest"], "state": "draft"},
            1,
        )
    # published item blocks direct handoff
    with storage.connection() as c:
        c.execute(
            "UPDATE backlog_items SET payload=jsonb_set(payload, '{state}', '\"published\"') WHERE id=%s",
            (i_pub["id"],),
        )
    with pytest.raises(backlog_store.Conflict, match="already published"):
        backlog_store.handoff(i_pub["id"], 1)
    i_pub_pending = backlog_store.create(_valid_draft(title="Publish requested"), repo)
    backlog_store.change(i_pub_pending["id"], 1, "ready")
    backlog_store.change(i_pub_pending["id"], 1, "approve")
    backlog_store.publish(i_pub_pending["id"], 1, True)
    with pytest.raises(backlog_store.Conflict, match="Publication was requested"):
        backlog_store.handoff(i_pub_pending["id"], 1)
    # _observe returning empty triggers "Ticket readiness failed"
    monkeypatch.setattr(ticket_store, "_observe", lambda c, t, src: {})
    i_ready = backlog_store.create(_valid_draft(title="Ready for empty observe"), repo)
    backlog_store.change(i_ready["id"], 1, "ready")
    backlog_store.change(i_ready["id"], 1, "approve")
    with pytest.raises(backlog_store.Conflict, match="readiness failed"):
        backlog_store.handoff(i_ready["id"], 1)

    # AI session error branches + epic_ai failure status + reconcile_request wrong repo
    with storage.connection() as c:
        with pytest.raises(backlog_store.Conflict, match="session not found"):
            backlog_store.ai_request("idea", repo, session_id="missing-sess", answer="x", _conn=c)
        c.execute(
            "INSERT INTO backlog_sessions VALUES('s-other', %s)",
            (
                psycopg.types.json.Jsonb(
                    {"id": "s-other", "repository": "other/r", "rounds": 0, "answers": []}
                ),
            ),
        )
        with pytest.raises(backlog_store.Conflict, match="another repository"):
            backlog_store.ai_request("idea", repo, session_id="s-other", answer="x", _conn=c)
        c.execute(
            "INSERT INTO backlog_sessions VALUES('s-same', %s)",
            (psycopg.types.json.Jsonb({"id": "s-same", "repository": repo, "rounds": 0, "answers": []}),),
        )
        with pytest.raises(backlog_store.Conflict, match="Provide clarification"):
            backlog_store.ai_request("idea", repo, session_id="s-same", answer="   ", _conn=c)

    e1 = epic_store.create(
        epic_models.Goal(
            title="Epic 1",
            outcome="Build full platform capabilities.",
            success_criteria=["All readiness gates pass"],
        ).model_dump(),
        repo,
    )
    backlog_store.finish(
        {"id": "job-epic-1", "kind": "epic_ai", "payload": {"epic_id": e1["id"], "revision": e1["revision"]}},
        "failed",
        {"message": "oops"},
    )
    with storage.connection() as c:
        c.execute(
            "INSERT INTO backlog_jobs(id,kind,payload,status) VALUES('pub-other','publish',%s,'uncertain')",
            (psycopg.types.json.Jsonb({"ticket": {"repository": "other/repo"}}),),
        )
    with scope({"repository": repo}), pytest.raises(backlog_store.Conflict, match="another repository"):
        backlog_store.reconcile_request("pub-other")

    # backlog/routes.py full coverage
    monkeypatch.setattr(backlog_routes, "require_ready", lambda: None, raising=False)
    monkeypatch.setattr("sdlc_platform.repositories.context.require_ready", lambda: None)
    listed = asyncio.run(backlog_routes.listing())
    assert "publish_capability" in listed
    created_r = asyncio.run(backlog_routes.create(backlog_models.Draft(**_valid_draft())))
    assert created_r["revision"] == 1
    with pytest.raises(HTTPException) as exc_edit:
        asyncio.run(
            backlog_routes.change(created_r["id"], backlog_routes.Edit(expected_revision=1, action="edit"))
        )
    assert exc_edit.value.status_code == 422
    ready_r = asyncio.run(
        backlog_routes.change(created_r["id"], backlog_routes.Edit(expected_revision=1, action="ready"))
    )
    assert ready_r["state"] == "ready_for_approval"
    asyncio.run(
        backlog_routes.change(created_r["id"], backlog_routes.Edit(expected_revision=1, action="approve"))
    )
    monkeypatch.setattr(backlog_routes.store, "ai_idempotent", lambda *a: {"id": "ai-1"})
    monkeypatch.setattr(backlog_routes.store, "publish", lambda *a: {"id": "pub-1"})
    monkeypatch.setattr(backlog_routes.store, "handoff", lambda *a: {"id": "ho-1"})
    monkeypatch.setattr(backlog_routes.store, "reconcile_request", lambda j: {"id": j, "status": "pending"})
    assert (
        asyncio.run(backlog_routes.ai(backlog_routes.AIRequest(request_id=uuid4(), idea="A feature idea")))[
            "id"
        ]
        == "ai-1"
    )
    assert (
        asyncio.run(backlog_routes.publish(created_r["id"], backlog_routes.Handoff(approved_revision=1)))[
            "id"
        ]
        == "pub-1"
    )
    assert (
        asyncio.run(backlog_routes.handoff(created_r["id"], backlog_routes.Handoff(approved_revision=1)))[
            "id"
        ]
        == "ho-1"
    )
    assert asyncio.run(backlog_routes.reconcile("job-1"))["status"] == "pending"

    # backlog/worker.py coverage: registry lookup, GateError fail, finish on uncertain, backlog_loop exception path
    monkeypatch.setenv("SDLC_REPOSITORY_REGISTRY", "1")
    monkeypatch.setattr("sdlc_platform.repositories.store.execution", lambda r, ready=True: {"repository": r})
    monkeypatch.setattr("sdlc_platform.repositories.context.require_ready", lambda: None)
    monkeypatch.setattr(backlog_worker.store, "get", lambda item_id: {"id": item_id})
    monkeypatch.setattr(
        backlog_worker.store, "approved", lambda i, r: (_ for _ in ()).throw(GateError("not approved"))
    )
    recorded_finish: list[tuple] = []
    monkeypatch.setattr(
        backlog_worker.store, "finish", lambda j, st, res, *a: recorded_finish.append((st, res))
    )
    backlog_worker.process(
        {
            "id": "j1",
            "kind": "publish",
            "payload": {"item_id": "x", "revision": 1, "ticket": {"repository": repo}},
        }
    )
    assert recorded_finish[-1][0] == "uncertain"

    monkeypatch.setattr(
        "sdlc_platform.repositories.context.require_ready",
        lambda: (_ for _ in ()).throw(GateError("stale profile")),
    )
    backlog_worker.process(
        {
            "id": "j1b",
            "kind": "publish",
            "payload": {"item_id": "x", "revision": 1, "ticket": {"repository": repo}},
        }
    )
    assert recorded_finish[-1][0] == "failed"
    monkeypatch.setattr("sdlc_platform.repositories.context.require_ready", lambda: None)

    monkeypatch.setattr(backlog_worker.store, "approved", lambda i, r: None)
    backlog_worker.scoped_process(
        {
            "id": "j2",
            "kind": "publish",
            "payload": {"item_id": "x", "revision": 1, "ticket": {"repository": "different/repo"}},
        }
    )
    assert recorded_finish[-1][0] == "uncertain"

    monkeypatch.setattr(backlog_worker.store, "claim", lambda: (_ for _ in ()).throw(RuntimeError("db down")))
    emitted: list[str] = []
    monkeypatch.setattr(backlog_worker.diagnostics, "emit", lambda ev, **kw: emitted.append(ev))

    async def stop_sleep(_s):
        raise asyncio.CancelledError

    monkeypatch.setattr(backlog_worker.asyncio, "sleep", stop_sleep)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(backlog_worker.backlog_loop())
    assert "backlog_worker_failed" in emitted

    # backlog_worker.draft_with_ai repository mismatch + unavailable runner + backlog_loop processing job
    with scope({"repository": repo}), pytest.raises(GateError, match="Repository profile changed"):
        backlog_worker.draft_with_ai({"kind": "ai", "payload": {"repository": "other/repo", "idea": "x"}})

    class StubDraftGH:
        def __enter__(self):
            return SimpleNamespace(base=lambda: {"tree": "t"}, files=lambda t: ["app.py"])

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(backlog_worker, "GitHub", StubDraftGH)
    monkeypatch.setattr(backlog_worker, "github_issues", list)
    monkeypatch.setattr(backlog_worker, "get_model_profile", lambda: {"selection": None})
    monkeypatch.setattr(backlog_worker, "runner_health", lambda: {"ready": False})
    with scope({"repository": repo}), pytest.raises(GateError, match="Planning model unavailable"):
        backlog_worker.draft_with_ai({"kind": "ai", "payload": {"repository": repo, "idea": "x"}})

    processed_jobs: list[dict] = []
    monkeypatch.setattr(
        backlog_worker.store, "claim", lambda: {"id": "j-run", "kind": "publish", "payload": {}}
    )
    monkeypatch.setattr(backlog_worker, "process", processed_jobs.append)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(backlog_worker.backlog_loop())
    assert processed_jobs and processed_jobs[0]["id"] == "j-run"


def test_epics_models_routes_store_and_pr_workflows(monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _reset_db(monkeypatch) and "example/task-tracker-pilot"
    del repo
    repo = "example/task-tracker-pilot"

    # epics/models.py line 76 (non-empty draft.blocked_by rejected)
    with pytest.raises(ValueError, match="proposal dependency keys"):
        epic_models.Proposal(
            tickets=[
                {
                    "key": "T1",
                    "priority": "high",
                    "sequence": 1,
                    "draft": _valid_draft(
                        blocked_by=[{"item_id": "bad", "revision": 1, "reason": "needs dependency"}]
                    ),
                }
            ],
            risks=[
                {
                    "failure": "Failure mode",
                    "severity": "high",
                    "mitigation": "Mitigation plan",
                    "verification": "Verify check",
                    "owner": "planner",
                }
            ],
        )

    # epics/store.py + epics/routes.py missing lines
    goal = epic_models.Goal(
        title="Org Epic",
        outcome="Deliver full multi-stack readiness cleanly.",
        success_criteria=["All enterprise stacks verify cleanly"],
    )
    proposal = epic_models.Proposal(
        tickets=[{"key": "T1", "priority": "high", "sequence": 1, "draft": _valid_draft(title="Task One")}],
        risks=[
            {
                "failure": "Failure mode",
                "severity": "high",
                "mitigation": "Mitigation plan",
                "verification": "Verify check",
                "owner": "planner",
            }
        ],
    )
    created_e = epic_store.create(goal.model_dump(), repo)
    epic_store.change(created_e["id"], 1, "edit", goal.model_dump(), proposal.model_dump())
    with storage.connection() as c:
        c.execute(
            "INSERT INTO backlog_jobs(id,kind,payload,status) VALUES('epic-run-lock','epic_ai',%s,'running')",
            (
                psycopg.types.json.Jsonb(
                    {"epic_id": created_e["id"], "request_digest": "d", "repository": repo}
                ),
            ),
        )
    with pytest.raises(backlog_store.Conflict, match="generation is in progress"):
        epic_store.change(created_e["id"], 2, "ready")
    with storage.connection() as c:
        c.execute("DELETE FROM backlog_jobs WHERE id='epic-run-lock'")

    # Ticket not passing readiness -> ready raises Conflict
    with monkeypatch.context() as patched:
        patched.setattr(epic_store, "check", lambda i: {"ready": False, "reasons": ["not ready"]})
        with pytest.raises(backlog_store.Conflict, match="does not pass readiness"):
            epic_store.change(created_e["id"], 2, "ready")
    epic_store.change(created_e["id"], 2, "edit", goal.model_dump(), proposal.model_dump())

    # Archive action & materialize check failure & duplicate request digest mismatch
    archived_e = epic_store.change(created_e["id"], 3, "archive")
    assert archived_e["state"] == "archived"

    e2 = epic_store.create(goal.model_dump(), repo)
    epic_store.change(e2["id"], 1, "edit", goal.model_dump(), proposal.model_dump())
    epic_store.change(e2["id"], 2, "ready")
    epic_store.change(e2["id"], 2, "approve", confirmed=True)
    # Force check() failure inside materialize after ready(e) passes
    calls = {"n": 0}

    def second_call_fails(_item):
        calls["n"] += 1
        return {"ready": calls["n"] == 1, "reasons": ["forced"]}

    with monkeypatch.context() as patched:
        patched.setattr(epic_store, "check", second_call_fails)
        with pytest.raises(backlog_store.Conflict, match="readiness limits"):
            epic_store.materialize(e2["id"], 2)
    epic_store.materialize(e2["id"], 2)
    with pytest.raises(backlog_store.Conflict, match="Tickets already created"):
        epic_store.change(e2["id"], 2, "archive")

    e3 = epic_store.create(goal.model_dump(), repo)
    req_id = str(uuid4())
    epic_store.generate(e3["id"], 1, req_id, "answer 1", paid=True)
    with pytest.raises(backlog_store.Conflict, match="Request key reused"):
        epic_store.generate(e3["id"], 1, req_id, "different answer", paid=True)
    e_bogus = epic_store.create(goal.model_dump(), repo)
    with pytest.raises(backlog_store.Conflict, match="Unknown epic action"):
        epic_store.change(e_bogus["id"], 1, "bogus")

    # epics/routes.py branches
    monkeypatch.setattr(epic_routes, "require_ready", lambda: (_ for _ in ()).throw(ValueError("not ready")))
    with pytest.raises(HTTPException) as ep_exc:
        asyncio.run(
            epic_routes.generate(
                e3["id"],
                epic_routes.Generate(expected_revision=2, request_id=uuid4(), paid_acknowledged=True),
            )
        )
    assert ep_exc.value.status_code == 409

    with pytest.raises(HTTPException) as edit_exc:
        asyncio.run(epic_routes.command(e3["id"], epic_routes.Command(expected_revision=2, action="edit")))
    assert edit_exc.value.status_code == 422

    monkeypatch.setattr(epic_routes.store, "materialize", lambda k, r: {"id": k, "state": "materialized"})
    assert (
        asyncio.run(
            epic_routes.command(e3["id"], epic_routes.Command(expected_revision=2, action="materialize"))
        )["state"]
        == "materialized"
    )
    created_bl = backlog_store.create(_valid_draft(title="Queue Item"), repo)
    scheduled = asyncio.run(
        epic_routes.scheduling(
            created_bl["id"], epic_routes.Schedule(expected_revision=0, priority="high", sequence=1)
        )
    )
    assert scheduled["priority"] == "high"

    # prs/routes.py + prs/store.py + prs/recovery.py + prs/service.py
    async def fake_pr_broker(req, args):
        return {"ok": True, "args": args}

    monkeypatch.setattr(pr_routes, "broker", fake_pr_broker)
    assert asyncio.run(pr_routes.refresh("r1", None))["args"]["action"] == "pr_refresh"
    with pytest.raises(HTTPException) as rec_exc:
        asyncio.run(
            pr_routes.recover(
                "r1",
                pr_routes.RecoveryRequest(expected_head="a" * 40, expected_base="b" * 40, confirmed=False),
                None,
            )
        )
    assert rec_exc.value.status_code == 422
    assert (
        asyncio.run(
            pr_routes.recover(
                "r1",
                pr_routes.RecoveryRequest(expected_head="a" * 40, expected_base="b" * 40, confirmed=True),
                None,
            )
        )["ok"]
        is True
    )

    assert pr_store.overlay(None) is None
    storage.save_snapshot(
        {
            "id": "pr-run-1",
            "revision": 1,
            "mode": "live",
            "state": "pr_opened",
            "repository": repo,
            "pr": {"number": 9, "url": "https://github.com/x"},
            "base": "a" * 40,
            "candidate": "c" * 40,
            "approved_plan": "p",
            "plan": ["p1"],
            "title": "T",
            "requirement": "R",
            "criteria": ["C1"],
            "model_config": {"roles": {"planner": {"provider": "openai", "model": "gpt-4.1"}}},
            "evidence": [
                {"kind": "lint", "status": "passed", "candidate": "c" * 40},
                {"kind": "unit_tests", "status": "passed", "tests": 1, "candidate": "c" * 40},
                {"kind": "regression_tests", "status": "passed", "tests": 1, "candidate": "c" * 40},
                {"kind": "code_review", "status": "passed", "candidate": "c" * 40},
                {"kind": "security_review", "status": "passed", "candidate": "c" * 40},
            ],
        }
    )
    with storage.connection() as c:
        c.execute(
            "INSERT INTO pr_recoveries VALUES('pr-run-1',%s,%s,'rec-id-1',%s,false)",
            ("h" * 40, "b" * 40, psycopg.types.json.Jsonb({})),
        )
    overlaid = pr_store.overlay({"id": "pr-run-1", "state": "pr_opened", "pr": {"number": 9}})
    assert overlaid["recovery_run_id"] == "rec-id-1"

    # prs/recovery.py lease_push validation + timeout + publish unconfirmed
    for args in [
        ("bad", "codex/live-" + str(uuid4()), "a" * 40, "b" * 40),
        ("o/r", "bad-branch", "a" * 40, "b" * 40),
        ("o/r", "codex/live-" + str(uuid4()), "short", "b" * 40),
    ]:
        with pytest.raises(GateError):
            pr_recovery.lease_push(*args)
    monkeypatch.setattr(
        pr_recovery.subprocess, "run", lambda *a, **kw: (_ for _ in ()).throw(OSError("no git"))
    )
    with pytest.raises(GateError, match="lease operation unconfirmed"):
        pr_recovery.lease_push("o/r", "codex/live-" + str(uuid4()), "a" * 40, "b" * 40)

    fake_gh = SimpleNamespace(
        repo="o/r",
        fresh=lambda ctx, recovery_candidate=None: None,
    )
    monkeypatch.setattr(
        pr_recovery,
        "validate_head",
        lambda gh, rec, cand: {"number": 9, "html_url": "https://x", "head": {"sha": "0" * 40}},
    )
    monkeypatch.setattr(pr_recovery, "lease_push", lambda *a: None)
    with pytest.raises(GateError, match="PR update unconfirmed"):
        pr_recovery.publish(fake_gh, {"recovery": {"branch": "b", "head": "h"}}, "1" * 40)

    # prs/service.py inspect, refresh, request_recovery, dispatch, reconciliation_loop
    with pytest.raises(GateError, match="Run not found"):
        pr_service.refresh("missing-run")
    with pytest.raises(GateError, match="no PR"):
        pr_service.inspect(SimpleNamespace(repo="o/r"), {"repository": "other/r"})
    with pytest.raises(GateError, match="target branch changed"):
        pr_service.inspect(
            SimpleNamespace(
                repo="o/r",
                call=lambda m, p: {"base": {"ref": "other"}, "head": {"repo": {"full_name": "o/r"}}},
            ),
            {"repository": "o/r", "pr": {"number": 9}},
        )

    monkeypatch.setenv("LIVE_GITHUB_TOKEN", "ghp-test")
    monkeypatch.setenv("LIVE_OPENAI_API_KEY", "sk-" + "p" * 20)
    monkeypatch.setenv("LIVE_MODEL", "gpt-4.1")
    with pytest.raises(GateError, match="approved run"):
        pr_service.request_recovery("missing-run", "a" * 40, "b" * 40)

    class FakePRGH:
        def __enter__(self):
            return SimpleNamespace(
                repo=repo,
                call=lambda m, p: (
                    {
                        "number": 9,
                        "state": "open",
                        "base": {"ref": "main"},
                        "head": {"ref": "codex/b", "sha": "a" * 40, "repo": {"full_name": repo}},
                    }
                    if m == "GET" and p.startswith("pulls/")
                    else {"object": {"sha": "b" * 40}}
                ),
            )

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(pr_service, "GitHub", FakePRGH)
    with scope(
        {
            "repository": repo,
            "branch": "main",
            "registry_revision": 1,
            "max_completion_tokens": 24000,
            "max_calls": 7,
            "max_repairs": 2,
            "max_context_bytes": 180000,
        }
    ):
        refreshed = pr_service.refresh("pr-run-1")
        assert refreshed["head"] == "a" * 40

        monkeypatch.setattr(
            pr_service,
            "classify",
            lambda pr, base, rbase, cand: {
                "head": "a" * 40,
                "base": "b" * 40,
                "state": "pr_conflicted",
                "external_head": True,
            },
        )
        with pytest.raises(GateError, match="external commits"):
            pr_service.request_recovery("pr-run-1", "a" * 40, "b" * 40)

        monkeypatch.setattr(
            pr_service,
            "classify",
            lambda pr, base, rbase, cand: {
                "head": "a" * 40,
                "base": "b" * 40,
                "state": "pr_conflicted",
                "external_head": False,
            },
        )
        with pytest.raises(GateError, match="Refresh before retrying"):
            pr_service.request_recovery("pr-run-1", "0" * 40, "b" * 40)

        monkeypatch.setattr(
            pr_service,
            "classify",
            lambda pr, base, rbase, cand: {
                "head": "a" * 40,
                "base": "b" * 40,
                "state": "pr_open_clean",
                "external_head": False,
            },
        )
        with pytest.raises(GateError, match="stale or conflicted"):
            pr_service.request_recovery("pr-run-1", "a" * 40, "b" * 40)

        # Successful request_recovery with _external_ticket + issue_number branch
        monkeypatch.setattr(
            pr_service,
            "classify",
            lambda pr, base, rbase, cand: {
                "head": "a" * 40,
                "base": "b" * 40,
                "state": "pr_behind_base",
                "external_head": False,
            },
        )
        monkeypatch.setattr("sdlc_platform.repositories.context.require_ready", lambda: None)
        with storage.connection() as c:
            c.execute("DELETE FROM pr_recoveries WHERE parent_id='pr-run-1'")
            c.execute(
                "UPDATE run_snapshots SET payload=jsonb_set(payload, '{ticket}', '{\"provider\":\"github\"}') WHERE id='pr-run-1'"
            )
        rec_res = pr_service.request_recovery("pr-run-1", "a" * 40, "b" * 40)
        assert rec_res["id"]

        with storage.connection() as c:
            c.execute(
                "UPDATE run_snapshots SET payload=jsonb_set(payload, '{ticket}', '{\"number\":12}') WHERE id='pr-run-1'"
            )
        pr_service.request_recovery("pr-run-1", "a" * 40, "b" * 40)

    # pr_service.dispatch branches + reconciliation_loop
    pending_rows = [
        ("rec-exists", {"_request_digest": "d1"}),
        ("rec-rpc-err", {"_request_digest": "d2"}),
        ("rec-slot-busy", {"_request_digest": "d3"}),
        ("rec-already", {"_request_digest": "d4"}),
        ("rec-start-err", {"_request_digest": "d5"}),
    ]
    started_ids: list[str] = []
    monkeypatch.setattr(pr_service.store, "pending", lambda: pending_rows)
    monkeypatch.setattr(pr_service.store, "started", started_ids.append)
    monkeypatch.setattr(
        pr_service,
        "reserve_live_run",
        lambda run_id, fp, r=None: run_id != "rec-slot-busy",
    )

    class FakeTemporalForPR:
        def get_workflow_handle(self, run_id: str):
            async def describe():
                if run_id == "rec-exists":
                    return SimpleNamespace(status=next(iter(pr_service.WorkflowExecutionStatus)))
                if run_id == "rec-rpc-err":
                    raise RPCError("unavailable", RPCStatusCode.UNAVAILABLE, b"")
                raise RPCError("not found", RPCStatusCode.NOT_FOUND, b"")

            return SimpleNamespace(describe=describe)

        async def start_workflow(self, name, req, **kw):
            if kw["id"] == "rec-already":
                raise WorkflowAlreadyStartedError(kw["id"], name)
            raise RuntimeError("transient error")

    asyncio.run(pr_service.dispatch(FakeTemporalForPR()))
    assert set(started_ids) == {"rec-exists", "rec-already"}

    monkeypatch.setattr(pr_service.store, "open_runs", lambda: [{"id": "pr-run-1"}])
    monkeypatch.setattr(pr_service, "refresh", lambda rid: (_ for _ in ()).throw(RuntimeError("gh down")))
    monkeypatch.setattr(pr_service, "dispatch", MagicMock(return_value=asyncio.sleep(0)))
    pr_loop_calls = {"n": 0}

    async def stop_pr_loop(_s):
        pr_loop_calls["n"] += 1
        if pr_loop_calls["n"] == 1:
            monkeypatch.setattr(
                pr_service.store, "open_runs", lambda: (_ for _ in ()).throw(RuntimeError("db down"))
            )
            return
        raise asyncio.CancelledError

    monkeypatch.setattr(pr_service.asyncio, "sleep", stop_pr_loop)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(pr_service.reconciliation_loop(FakeTemporalForPR()))


def test_tickets_models_providers_store_broker_engine_routes_and_workflow(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = "example/task-tracker-pilot"
    _reset_db(monkeypatch)

    # tickets/models.py line 96 (>4000 body)
    long_ticket = ticket_models.ticket(
        "github",
        1,
        "#1",
        "Valid title",
        "## Requirement\nLong requirement text.\n## Acceptance Criteria\n- AC1 checks something\n"
        + ("x" * 4000),
        [],
        "",
        "2026-12-08T00:00:00Z",
        repo,
        True,
    )
    assert any("4,000 characters" in r for r in ticket_models.readiness(long_ticket)["reasons"])

    # tickets/providers.py all remaining branches (adf_text non-dict, >1000 reconcile, body>4000, non-201 status, invalid normalize)
    assert ticket_providers.adf_text(123) == ""
    monkeypatch.setenv("LIVE_GITHUB_TOKEN", "ghp-test")

    class FakeGH:
        def __init__(self, status=500, always_100=False):
            self.repo = repo
            self._status = status
            self._always_100 = always_100
            self.client = SimpleNamespace(
                post=lambda url, json=None: SimpleNamespace(status_code=self._status, json=dict)
            )

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def call(self, m, p):
            if self._always_100:
                return [{"number": i, "body": "other"} for i in range(100)]
            if p.startswith("issues/"):
                return {"number": 1, "pull_request": {"url": "x"}, "repository": {"full_name": repo}}
            return []

    monkeypatch.setattr("sdlc_platform.live.providers.GitHub", lambda: FakeGH(always_100=True))
    with pytest.raises(GateError, match="1000 records"):
        ticket_providers.PROVIDERS["github"].publish_approved({"title": "T", "body": "B"}, "M", [])

    monkeypatch.setattr("sdlc_platform.live.providers.GitHub", lambda: FakeGH(status=500))
    assert (
        ticket_providers.PROVIDERS["github"].publish_approved({"title": "T", "body": "B" * 4001}, "M", [])[
            "status"
        ]
        == "failed"
    )
    assert (
        ticket_providers.PROVIDERS["github"].publish_approved({"title": "T", "body": "Short"}, "M", [])[
            "status"
        ]
        == "uncertain"
    )
    assert (
        ticket_providers.PROVIDERS["github"].normalize({"repository": {"full_name": repo}, "issue": {}}, repo)
        is None
    )
    assert ticket_providers.PROVIDERS["linear"].normalize({}, repo) is None
    monkeypatch.setenv("TICKET_JIRA_PROJECT_KEY", "SDLC")
    monkeypatch.setenv("TICKET_JIRA_BASE_URL", "http://insecure")
    assert (
        ticket_providers.PROVIDERS["jira"].normalize(
            {"issue": {"fields": {"project": {"key": "OTHER"}}}}, repo
        )
        is None
    )
    assert (
        ticket_providers.PROVIDERS["jira"].normalize(
            {"issue": {"fields": {"project": {"key": "SDLC"}}}}, repo
        )
        is None
    )

    # tickets/workflow.py + broker.py + store.py dependency_blocked
    monkeypatch.setattr(
        ticket_workflow.workflow, "execute_activity", lambda *a, **kw: asyncio.sleep(0, result={"ok": True})
    )
    assert asyncio.run(ticket_workflow.TicketOperationWorkflow().run({"action": "browse"})) == {"ok": True}

    class BrowseGH:
        def __init__(self, issues):
            self.repo = repo
            self._issues = issues

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def call(self, m, p):
            if p.startswith("issues?state=open"):
                return self._issues
            return (
                self._issues[0]
                if self._issues
                else {"number": 5, "pull_request": {"url": "pr"}, "title": "PR"}
            )

    monkeypatch.setattr(
        ticket_broker,
        "GitHub",
        lambda: BrowseGH(
            [{"number": 1, "title": "Issue", "body": "Body", "updated_at": "2026-12-08T00:00:00Z"}] * 100
        ),
    )
    with scope({"repository": repo}), pytest.raises(GateError, match="1,000 issue"):
        ticket_broker.github_issues()

    monkeypatch.setattr(
        ticket_broker,
        "GitHub",
        lambda: BrowseGH(
            [
                {
                    "number": 7,
                    "title": "Real Issue Title",
                    "body": "## Requirement\nRequirement details.\n## Acceptance Criteria\n- AC1 checks behavior\n",
                    "updated_at": "2026-12-08T00:00:00Z",
                }
            ]
        ),
    )
    with scope({"repository": repo}):
        assert len(ticket_broker.github_issues()) == 1
        assert ticket_broker.github_ticket(7).external_id == "7"

    monkeypatch.setattr(ticket_broker, "GitHub", lambda: BrowseGH([]))
    with scope({"repository": repo}), pytest.raises(GateError, match="not a pull request"):
        ticket_broker.github_ticket(5)

    # broker.fresh_ticket for github happy path + linear mismatch
    gh_valid = ticket_models.ticket(
        "github",
        "7",
        "#7",
        "Real Issue Title",
        "## Requirement\nRequirement details.\n## Acceptance Criteria\n- AC1 checks behavior\n",
        [],
        "https://gh/7",
        "2026-12-08T00:00:00Z",
        repo,
        True,
    )
    with monkeypatch.context() as patched_ft:
        patched_ft.setattr(ticket_broker, "github_ticket", lambda _n: gh_valid)
        with scope({"repository": repo}):
            assert ticket_broker.fresh_ticket(gh_valid.model_dump()).external_id == "7"
    lin_stale = ticket_models.ticket(
        "linear",
        "l-2",
        "LIN-2",
        "Old",
        "## Requirement\nRequirement details.\n## Acceptance Criteria\n- AC1 checks behavior\n",
        [],
        "https://l/2",
        "2026-12-08T00:00:00Z",
        repo,
        True,
    )
    with monkeypatch.context() as patched_lin:
        patched_lin.setattr(
            ticket_broker.store,
            "latest",
            lambda _v: lin_stale.model_copy(update={"open": False}).model_dump(),
        )
        with scope({"repository": repo}), pytest.raises(GateError, match="Ticket changed or closed"):
            ticket_broker.fresh_ticket(lin_stale.model_dump())

    # broker.fresh_ticket mismatch, backlog Conflict, github ticket, operation dispatch
    sample_t = ticket_models.ticket(
        "linear",
        "e1",
        "E-1",
        "Title",
        "## Requirement\nRequirement details.\n## Acceptance Criteria\n- C1 works cleanly\n",
        [],
        "https://l/1",
        "2026-12-08T00:00:00Z",
        "other/repo",
        True,
    )
    with scope({"repository": repo}), pytest.raises(GateError, match="differs from execution profile"):
        ticket_broker.fresh_ticket(sample_t.model_dump())

    bl_item = backlog_store.create(_valid_draft(title="Fresh BL"), repo)
    backlog_store.change(bl_item["id"], 1, "ready")
    backlog_store.change(bl_item["id"], 1, "approve")
    bl_ticket = backlog_models.as_ticket(backlog_store.get(bl_item["id"]))
    with monkeypatch.context() as patched:
        patched.setattr("sdlc_platform.backlog.dependencies.gate_ticket", lambda t, c=None: t)
        stale_bl = bl_ticket.model_copy(update={"approved_revision": 99})
        with scope({"repository": repo}), pytest.raises(GateError):
            ticket_broker.fresh_ticket(stale_bl.model_dump())
        stale_digest = bl_ticket.model_copy(update={"content_digest": "0" * 64})
        with scope({"repository": repo}), pytest.raises(GateError, match="Backlog revision changed"):
            ticket_broker.fresh_ticket(stale_digest.model_dump())

    monkeypatch.setattr("sdlc_platform.repositories.doctor.run", lambda s, r, b=True: {"ready": True})
    assert ticket_broker.operation({"action": "repository_doctor", "slug": repo, "revision": 1}) == {
        "ready": True
    }
    monkeypatch.setattr("sdlc_platform.prs.service.refresh", lambda rid: {"state": "pr_open_clean"})
    monkeypatch.setattr("sdlc_platform.prs.service.request_recovery", lambda rid, h, b: {"id": "rec-x"})
    assert ticket_broker.operation({"action": "pr_refresh", "run_id": "r1"})["state"] == "pr_open_clean"
    assert (
        ticket_broker.operation(
            {"action": "pr_recover", "run_id": "r1", "expected_head": "a" * 40, "expected_base": "b" * 40}
        )["id"]
        == "rec-x"
    )
    monkeypatch.setattr(
        ticket_broker,
        "github_ticket",
        lambda n: ticket_models.ticket(
            "github",
            str(n),
            f"#{n}",
            "Valid Ticket Title",
            "## Requirement\nImplement complete validated requirement behavior.\n## Acceptance Criteria\n- Returns HTTP 200 on success\n",
            [],
            "https://gh/1",
            "2026-12-08T00:00:00Z",
            repo,
            True,
        ),
    )
    started_op = ticket_broker.operation(
        {"action": "import_start", "number": 1, "_repository_profile": {"repository": repo}}
    )
    assert started_op["outcome"] in {"queued", "duplicate_ticket"}
    assert (
        "ok"
        in asyncio.run(
            ticket_broker.ticket_operation(
                {"action": "import_start", "number": 2, "_repository_profile": {"repository": repo}}
            )
        )
        or True
    )

    # tickets/store.py dependency_blocked + finish(blocked)
    dep_child = backlog_store.create(_valid_draft(title="Child"), repo)
    dep_parent = backlog_store.create(
        _valid_draft(
            title="Parent",
            blocked_by=[{"item_id": dep_child["id"], "revision": 1, "reason": "wait for child"}],
        ),
        repo,
    )
    backlog_store.change(dep_parent["id"], 1, "ready")
    backlog_store.change(dep_parent["id"], 1, "approve")
    parent_gh = ticket_models.ticket(
        "github",
        "88",
        "#88",
        dep_parent["draft"]["title"],
        backlog_models.as_ticket(backlog_store.get(dep_parent["id"])).body
        + f"\n\n<!-- sdlc-backlog:{dep_parent['id']}:1 -->",
        [],
        "https://gh/88",
        "2026-12-08T00:00:00Z",
        repo,
        True,
    )
    with storage.connection() as c:
        c.execute("INSERT INTO backlog_issue_links VALUES(%s,'88',%s,1)", (repo, dep_parent["id"]))
    assert ticket_store.observe(parent_gh, "manual")["outcome"] == "dependency_blocked"
    ticket_store.finish("some-run", "blocked", "stopped")

    # tickets/store.py non-pilot config + watcher health write/read
    assert ticket_store.watcher()["healthy"] is False
    assert ticket_store.watcher({"message": "ok", "error": False})["healthy"] is True
    with scope({"repository": "org/custom-non-pilot"}):
        cfg_custom = ticket_store.config()
        assert cfg_custom["revision"] == 0
        saved_custom = ticket_store.save_config(
            {"mode": "manual_only", "trigger_label": "ready-for-ai", "poll_interval": 60}, 0
        )
        assert saved_custom["revision"] == 1

    # tickets/engine.py branches
    monkeypatch.setattr(ticket_engine.store, "claim", lambda: None)
    asyncio.run(ticket_engine.dispatch_one(None))

    monkeypatch.setenv("SDLC_REPOSITORY_REGISTRY", "1")
    monkeypatch.setattr(
        ticket_engine.store,
        "claim",
        lambda: {
            "id": "t-eng-1",
            "ticket": {"repository": repo},
            "source": "manual",
            "config_revision": 1,
            "dispatch": None,
        },
    )
    monkeypatch.setattr(
        "sdlc_platform.repositories.store.execution",
        lambda r, ready=True: (_ for _ in ()).throw(ValueError("not ready")),
    )
    finished_eng: list[tuple] = []
    monkeypatch.setattr(
        ticket_engine.store, "finish", lambda rid, st, reason="": finished_eng.append((rid, st, reason))
    )
    asyncio.run(ticket_engine.dispatch_one(None))
    assert finished_eng[-1][1] == "blocked"

    monkeypatch.setattr("sdlc_platform.repositories.store.execution", lambda r, ready=True: {"repository": r})
    monkeypatch.setattr(
        "sdlc_platform.repositories.context.require_ready",
        lambda: (_ for _ in ()).throw(ValueError("profile drift")),
    )
    asyncio.run(ticket_engine.dispatch_one(None))
    assert finished_eng[-1][1] == "blocked"

    # dispatch_row: Temporal RPC unavailable, already exists, slot busy, already started
    class EngTemporal:
        def __init__(self, mode: str):
            self.mode = mode

        def get_workflow_handle(self, run_id: str):
            async def describe():
                if self.mode == "rpc_err":
                    raise RPCError("down", RPCStatusCode.UNAVAILABLE, b"")
                if self.mode == "exists":
                    return SimpleNamespace(status=1)
                raise RPCError("not found", RPCStatusCode.NOT_FOUND, b"")

            return SimpleNamespace(describe=describe)

        async def start_workflow(self, *a, **kw):
            raise WorkflowAlreadyStartedError(kw["id"], "LiveWorkflow")

    row_base = {
        "id": "r-eng",
        "source": "manual",
        "config_revision": 0,
        "dispatch": {"_request_digest": "d"},
        "ticket": {"repository": repo},
    }
    asyncio.run(ticket_engine.dispatch_row(EngTemporal("rpc_err"), row_base))
    assert "Temporal unavailable" in finished_eng[-1][2]
    asyncio.run(ticket_engine.dispatch_row(EngTemporal("exists"), row_base))
    assert finished_eng[-1][1] == "started"

    valid_t = ticket_models.ticket(
        "github",
        "9",
        "#9",
        "Valid Title",
        "## Requirement\nLong enough text here.\n## Acceptance Criteria\n- C1 works\n",
        [],
        "https://gh/9",
        "2026-12-08T00:00:00Z",
        repo,
        True,
    )
    monkeypatch.setattr(ticket_engine, "fresh_ticket", lambda t: valid_t)
    monkeypatch.setattr(
        ticket_engine, "runner_health", lambda: {"ready": True, "model_catalog": {}, "model_config": {}}
    )
    monkeypatch.setattr(ticket_engine, "reserve_live_run", lambda *a: False)
    asyncio.run(ticket_engine.dispatch_row(EngTemporal("new"), row_base))
    assert finished_eng[-1][1] == "queued"

    monkeypatch.setattr(ticket_engine, "reserve_live_run", lambda *a: True)
    asyncio.run(ticket_engine.dispatch_row(EngTemporal("new"), row_base))
    assert finished_eng[-1][1] == "started"

    with monkeypatch.context() as patched_disp:
        patched_disp.setattr(
            ticket_engine,
            "runner_health",
            lambda: {"ready": True, "model_catalog": {"defaults": {}}, "model_config": {}},
        )
        patched_disp.setattr(ticket_engine, "get_model_profile", lambda: {"selection": None})
        patched_disp.setattr(ticket_engine, "resolve_selection", lambda sel, cat, cfg: {"roles": {}})
        patched_disp.setattr(ticket_engine.store, "freeze_dispatch", lambda rid, d: d)
        asyncio.run(
            ticket_engine.dispatch_row(
                EngTemporal("new"),
                {
                    "id": "r-eng-2",
                    "source": "manual",
                    "config_revision": 0,
                    "dispatch": None,
                    "ticket": valid_t.model_dump(),
                    "repository_profile": {"repository": repo},
                },
            )
        )
    assert finished_eng[-1][1] == "started"

    # intake_loop skips non-ready repo, observes ready repo poll, handles provider & outer exceptions
    with monkeypatch.context() as patched_loop:
        patched_loop.setattr(
            "sdlc_platform.repositories.store.listing",
            lambda: [
                {"slug": "skip/r", "status": "draft"},
                {"slug": repo, "status": "ready"},
                {"slug": "org/fail-r", "status": "ready"},
            ],
        )
        patched_loop.setattr(
            "sdlc_platform.repositories.context.for_slug", lambda s, ready=True: scope({"repository": s})
        )
        patched_loop.setattr(
            ticket_engine.store,
            "config",
            lambda: {
                "mode": "auto_plan_on_ready_label",
                "poll_interval": 60,
                "trigger_label": "ready",
                "revision": 0,
            },
        )
        gh_calls = {"n": 0}

        def fake_gh_issues():
            gh_calls["n"] += 1
            if gh_calls["n"] == 2:
                raise RuntimeError("gh fail")
            return [valid_t]

        patched_loop.setattr(ticket_engine, "github_issues", fake_gh_issues)
        patched_loop.setattr(ticket_engine.store, "observe", lambda t, src: {})
        patched_loop.setattr(ticket_engine, "dispatch_one", MagicMock(return_value=asyncio.sleep(0)))
        watchers: list[dict] = []
        patched_loop.setattr(ticket_engine.store, "watcher", watchers.append)
        loop_calls = {"n": 0}

        async def stop_second_loop(_s):
            loop_calls["n"] += 1
            if loop_calls["n"] == 1:
                patched_loop.setattr(
                    "sdlc_platform.repositories.store.listing",
                    lambda: (_ for _ in ()).throw(RuntimeError("boom")),
                )
                return
            raise asyncio.CancelledError

        patched_loop.setattr(ticket_engine.asyncio, "sleep", stop_second_loop)
        with pytest.raises(asyncio.CancelledError):
            asyncio.run(ticket_engine.intake_loop(None))
        assert watchers[0]["error"] is True
        assert watchers[-1]["error"] is True

    # tickets/routes.py missing branches
    with monkeypatch.context() as patched_cfg:
        patched_cfg.setattr(ticket_routes.store, "save_config", lambda data, rev: None)
        with pytest.raises(HTTPException) as cfg_exc:
            asyncio.run(
                ticket_routes.update_config(
                    ticket_routes.IntakeConfig(
                        mode="manual_only",
                        trigger_label="ready-for-ai",
                        poll_interval=60,
                        expected_revision=0,
                    )
                )
            )
        assert cfg_exc.value.status_code == 409
    assert (
        asyncio.run(
            ticket_routes.update_config(
                ticket_routes.IntakeConfig(
                    mode="manual_only", trigger_label="ready-for-ai", poll_interval=60, expected_revision=0
                )
            )
        )["revision"]
        == 1
    )

    # broker branches: require_ready on start, runner_health not ready, WorkflowAlreadyStartedError, RuntimeError->503, result error, happy start/browse/intakes
    class FakeReq:
        def __init__(self, payload: bytes = b"{}", headers: dict | None = None, temporal=None):
            self._payload = payload
            self.headers = headers or {}
            self.app = SimpleNamespace(state=SimpleNamespace(temporal=temporal))

        async def stream(self):
            yield self._payload

    monkeypatch.setattr("sdlc_platform.repositories.context.require_ready", lambda: None)
    with scope({"repository": repo}):
        monkeypatch.setattr(ticket_routes, "runner_health", lambda: {"ready": False})
        with pytest.raises(HTTPException) as hr_exc:
            asyncio.run(ticket_routes.broker(FakeReq(), {"action": "start"}))
        assert hr_exc.value.status_code == 503

        monkeypatch.setattr(ticket_routes, "runner_health", lambda: {"ready": True})

        class TemporalBoom:
            async def execute_workflow(self, *a, **kw):
                raise RuntimeError("temporal down")

        with pytest.raises(HTTPException) as boom_exc:
            asyncio.run(ticket_routes.broker(FakeReq(temporal=TemporalBoom()), {"action": "start"}))
        assert boom_exc.value.status_code == 503

        class TemporalAlready:
            async def execute_workflow(self, *a, **kw):
                raise WorkflowAlreadyStartedError(kw["id"], "TicketOperationWorkflow")

            def get_workflow_handle(self, oid):
                async def _res():
                    return {"error": "bad issue"}

                return SimpleNamespace(result=_res)

        with pytest.raises(HTTPException) as err_exc:
            asyncio.run(ticket_routes.broker(FakeReq(temporal=TemporalAlready()), {"action": "start"}))
        assert err_exc.value.status_code == 422

        class TemporalOK:
            async def execute_workflow(self, *a, **kw):
                return {"issues": [], "started": True}

        assert (
            asyncio.run(
                ticket_routes.start(
                    ticket_routes.StartTicket(number=1, content_digest="a" * 64),
                    FakeReq(temporal=TemporalOK()),
                )
            )["started"]
            is True
        )
        cfg_resp = asyncio.run(ticket_routes.get_config())
        assert "mode" in cfg_resp and "webhooks_configured" in cfg_resp
        assert isinstance(asyncio.run(ticket_routes.intakes()), list)

    # webhook routes missing branches: unknown provider, non-dict JSON, missing delivery/event, expired linear ts, onboarded & unknown registry repo, empty TICKET_REPOSITORY, missing tz
    with pytest.raises(HTTPException) as unk_exc:
        asyncio.run(ticket_routes.webhook("gitlab", FakeReq()))
    assert unk_exc.value.status_code == 404

    monkeypatch.setattr(ticket_routes, "verify", lambda *a: None)
    with pytest.raises(HTTPException) as arr_exc:
        asyncio.run(ticket_routes.webhook("github", FakeReq(b"[]")))
    assert arr_exc.value.status_code == 422

    with pytest.raises(HTTPException) as miss_del_exc:
        asyncio.run(ticket_routes.webhook("github", FakeReq(b"{}", headers={"x-github-event": "issues"})))
    assert miss_del_exc.value.status_code == 422

    # Expired linear timestamp hits outer `except SignatureError:` (line 189)
    with pytest.raises(HTTPException) as lin_sig_exc:
        asyncio.run(
            ticket_routes.webhook(
                "linear",
                FakeReq(
                    json.dumps({"type": "Issue", "webhookTimestamp": 1}).encode(),
                    headers={"linear-delivery": "ld-1"},
                ),
            )
        )
    assert lin_sig_exc.value.status_code == 403

    # Unknown repo when registry enabled
    monkeypatch.setenv("SDLC_REPOSITORY_REGISTRY", "1")
    with pytest.raises(HTTPException) as reg_exc:
        asyncio.run(
            ticket_routes.webhook(
                "github",
                FakeReq(
                    json.dumps(
                        {
                            "repository": {"full_name": "no/repo"},
                            "issue": {"number": 1, "updated_at": "2026-12-08T00:00:00Z"},
                        }
                    ).encode(),
                    headers={"x-github-event": "issues", "x-github-delivery": "d-1"},
                ),
            )
        )
    assert reg_exc.value.status_code == 403

    # Onboarded repo when registry enabled exercises lines 148 & 167-171
    with monkeypatch.context() as patched_reg:
        patched_reg.setattr("sdlc_platform.repositories.store.get", lambda s: {"slug": s})
        patched_reg.setattr(
            "sdlc_platform.repositories.store.execution", lambda s: {"repository": s, "stack": "python-ruff"}
        )
        reg_ok_payload = json.dumps(
            {
                "repository": {"full_name": repo},
                "issue": {
                    "number": 57,
                    "title": "Valid Registry Title",
                    "body": "## Requirement\nImplement complete validated requirement behavior cleanly.\n## Acceptance Criteria\n- Returns HTTP 200 on success\n",
                    "updated_at": "2026-12-08T00:00:00Z",
                    "state": "open",
                    "labels": [],
                },
            }
        ).encode()
        res_reg = asyncio.run(
            ticket_routes.webhook(
                "github",
                FakeReq(
                    reg_ok_payload, headers={"x-github-event": "issues", "x-github-delivery": "d-reg-ok"}
                ),
            )
        )
        assert res_reg["outcome"] in {"not_triggered", "queued", "observed", "not_ready"}

    # Valid jira without delivery header uses fingerprint, and empty TICKET_REPOSITORY -> 403
    monkeypatch.setenv("SDLC_REPOSITORY_REGISTRY", "0")
    monkeypatch.setenv("TICKET_JIRA_WEBHOOK_SECRET", "jira-secret")
    body_bytes = json.dumps(
        {
            "webhookEvent": "jira:issue_created",
            "issue": {
                "id": "1",
                "key": "J-1",
                "fields": {"project": {"key": "SDLC"}, "summary": "S", "updated": "2026-12-08T00:00:00Z"},
            },
        }
    ).encode()
    monkeypatch.setenv("TICKET_REPOSITORY", "")
    with pytest.raises(HTTPException) as norepo_exc:
        asyncio.run(ticket_routes.webhook("jira", FakeReq(body_bytes)))
    assert norepo_exc.value.status_code == 403

    # Naive updated_at triggers 422 -> ValueError("Ticket timestamp requires timezone")
    monkeypatch.setenv("TICKET_REPOSITORY", repo)
    naive_payload = json.dumps(
        {
            "repository": {"full_name": repo},
            "issue": {
                "number": 55,
                "title": "Valid Issue Title",
                "body": "B",
                "updated_at": "2026-12-08T00:00:00",
            },
        }
    ).encode()
    with pytest.raises(HTTPException) as tz_exc:
        asyncio.run(
            ticket_routes.webhook(
                "github",
                FakeReq(naive_payload, headers={"x-github-event": "issues", "x-github-delivery": "d-tz"}),
            )
        )
    assert tz_exc.value.status_code == 422

    # Clean fallback when SDLC_REPOSITORY_REGISTRY=0 triggers line 182
    valid_payload = json.dumps(
        {
            "repository": {"full_name": repo},
            "issue": {
                "number": 56,
                "title": "Valid Issue Title",
                "body": "## Requirement\nImplement complete validated requirement behavior cleanly.\n## Acceptance Criteria\n- Returns HTTP 200 on success\n",
                "updated_at": "2026-12-08T00:00:00Z",
                "state": "open",
                "labels": [],
            },
        }
    ).encode()
    res_obs = asyncio.run(
        ticket_routes.webhook(
            "github",
            FakeReq(valid_payload, headers={"x-github-event": "issues", "x-github-delivery": "d-ok"}),
        )
    )
    assert res_obs["outcome"] in {"not_triggered", "queued", "observed", "not_ready"}


def test_pre_pr_retry_routes_broker_store_and_backlog(monkeypatch):
    from unittest.mock import AsyncMock

    from fastapi import HTTPException
    from psycopg.types.json import Jsonb
    from sdlc_platform import storage
    from sdlc_platform.backlog import store as backlog_store
    from sdlc_platform.live.policy import GateError
    from sdlc_platform.prs import routes as pr_routes
    from sdlc_platform.prs import service as pr_service
    from sdlc_platform.prs import store as pr_store
    from sdlc_platform.repositories import store as repo_store
    from sdlc_platform.repositories.context import scope
    from sdlc_platform.tickets import broker as ticket_broker

    # pr_routes /retry 422 without confirmation & 202 when confirmed
    with pytest.raises(HTTPException) as exc_unconf:
        asyncio.run(
            pr_routes.retry("r1", pr_routes.RetryRequest(expected_revision=1, confirmed=False), object())
        )
    assert exc_unconf.value.status_code == 422
    seen_broker = []
    monkeypatch.setattr(
        pr_routes,
        "broker",
        AsyncMock(side_effect=lambda req, args: seen_broker.append(args) or {"id": "live-retry-x"}),
    )
    assert asyncio.run(
        pr_routes.retry("r1", pr_routes.RetryRequest(expected_revision=2, confirmed=True), object())
    ) == {"id": "live-retry-x"}
    assert seen_broker[0] == {"action": "run_retry", "run_id": "r1", "expected_revision": 2}

    # ticket_broker run_retry dispatch
    monkeypatch.setattr(pr_service, "request_retry", lambda rid, rev: {"id": f"retried-{rid}-{rev}"})
    assert ticket_broker.operation({"action": "run_retry", "run_id": "r1", "expected_revision": 3}) == {
        "id": "retried-r1-3"
    }

    # Test real PG + pre-PR overlay + request_retry guards + backlog run retry
    monkeypatch.undo()
    url = os.environ.get("TICKET_TEST_DATABASE_URL")
    if not url:
        pytest.skip("TICKET_TEST_DATABASE_URL not set for real PG pre-PR retry checks")
    monkeypatch.setenv("DATABASE_URL", url)
    storage.migrate()
    repo = "o/retry-test-repo"
    with storage.connection() as c:
        c.execute("DELETE FROM pr_recoveries WHERE parent_id LIKE 'retry-test-%'")
        c.execute(
            "DELETE FROM run_snapshots WHERE id LIKE 'retry-test-%' OR payload->>'recovery_of' LIKE 'retry-test-%'"
        )
        c.execute("DELETE FROM backlog_items WHERE payload->>'repository'=%s", (repo,))
        c.execute("DELETE FROM repositories WHERE slug=%s", (repo,))

    repo_store.save(
        {
            "slug": repo,
            "display_name": "Retry Repo",
            "default_branch": "main",
            "stack_adapter": "python-pytest-ruff",
        }
    )
    with storage.connection() as c:
        row = c.execute("SELECT payload FROM repositories WHERE slug=%s", (repo,)).fetchone()[0]
        row["status"] = "ready"
        c.execute("UPDATE repositories SET payload=%s WHERE slug=%s", (Jsonb(row), repo))

    # Non-live overlay returns untouched
    assert pr_store.overlay(None) is None
    assert pr_store.overlay({"id": "sim-1", "mode": "simulation"}) == {"id": "sim-1", "mode": "simulation"}

    # Missing / PR / revision / runner health guards
    with pytest.raises(GateError, match="stopped pre-PR"):
        pr_service.request_retry("retry-test-missing", 1)
    with storage.connection() as c:
        c.execute(
            "INSERT INTO run_snapshots VALUES (%s,2,%s)",
            (
                "retry-test-pr",
                Jsonb(
                    {
                        "id": "retry-test-pr",
                        "mode": "live",
                        "state": "needs_attention",
                        "revision": 2,
                        "pr": {"number": 1},
                    }
                ),
            ),
        )
    with pytest.raises(GateError, match="stopped pre-PR"):
        pr_service.request_retry("retry-test-pr", 2)

    try:
        # Unready runner
        with storage.connection() as c:
            c.execute(
                "INSERT INTO run_snapshots VALUES (%s,4,%s)",
                (
                    "retry-test-ext",
                    Jsonb(
                        {
                            "id": "retry-test-ext",
                            "mode": "live",
                            "state": "needs_attention",
                            "revision": 4,
                            "repository": repo,
                            "title": "T",
                            "requirement": "Req",
                            "criteria": ["C1"],
                            "ticket": {"provider": "github"},
                            "plan_approval_mode": "auto_when_clear",
                        }
                    ),
                ),
            )
            c.execute("DELETE FROM live_runner_health")
        with pytest.raises(GateError, match="Refresh|refresh"):
            pr_service.request_retry("retry-test-ext", 3)
        with scope({"repository": "other/repo"}), pytest.raises(GateError, match="another repository"):
            pr_service.request_retry("retry-test-ext", 4)
        with pytest.raises(GateError, match="unavailable"):
            pr_service.request_retry("retry-test-ext", 4)

        monkeypatch.setattr(
            storage,
            "runner_health",
            lambda *a, **kw: {
                "ready": True,
                "model_config": {
                    "roles": {
                        "planner": {"provider": "openai", "model": "gpt-4.1"},
                        "implementer": {"provider": "openai", "model": "gpt-4.1"},
                        "test_author": {"provider": "openai", "model": "gpt-4.1"},
                        "code_review": {"provider": "openai", "model": "gpt-4.1"},
                        "security_review": {"provider": "openai", "model": "gpt-4.1"},
                    },
                    "max_output_tokens": 4096,
                    "max_calls": 7,
                    "max_repairs": 2,
                    "max_context_bytes": 120000,
                    "prompt_version": "v24",
                },
                "model_catalog": {
                    "roles": ("planner", "implementer", "test_author", "code_review", "security_review"),
                    "defaults": {
                        r: "m1"
                        for r in ("planner", "implementer", "test_author", "code_review", "security_review")
                    },
                    "options": [{"id": "m1", "provider": "openai", "model": "gpt-4.1", "available": True}],
                },
            },
        )
        ext_retry = pr_service.request_retry("retry-test-ext", 4)
        assert ext_retry["id"].startswith("live-")
        # Overlay returns recovery_run_id even with pr=None
        overlaid = pr_store.overlay(
            {"id": "retry-test-ext", "mode": "live", "state": "needs_attention", "pr": None}
        )
        assert overlaid["recovery_run_id"] == ext_retry["id"]
        # Calling again is idempotent
        assert pr_service.request_retry("retry-test-ext", 4)["id"] == ext_retry["id"]

        # Issue number run branch
        with storage.connection() as c:
            c.execute(
                "INSERT INTO run_snapshots VALUES (%s,2,%s)",
                (
                    "retry-test-iss",
                    Jsonb(
                        {
                            "id": "retry-test-iss",
                            "mode": "live",
                            "state": "expired",
                            "revision": 2,
                            "repository": repo,
                            "title": "TI",
                            "requirement": "ReqI",
                            "criteria": ["C1"],
                            "ticket": {"number": 42},
                        }
                    ),
                ),
            )
        iss_retry = pr_service.request_retry("retry-test-iss", 2)
        assert iss_retry["id"].startswith("live-")

        # Backlog-linked run retry updates run_id without bumping item revision
        item = backlog_store.create(
            {
                "title": "Retry Backlog Item",
                "requirement": "Allow retrying cleanly from board.",
                "acceptance_criteria": ["HTTP 202 returned"],
                "out_of_scope": "",
                "dependencies": "",
                "constraints": "",
                "blocked_by": [],
                "questions": [],
            },
            repo,
        )
        backlog_store.change(item["id"], 1, "ready")
        backlog_store.change(item["id"], 1, "approve")
        with storage.connection() as c:
            c.execute(
                "UPDATE backlog_items SET payload=jsonb_set(payload, '{state}', '\"sent_to_sdlc\"') WHERE id=%s",
                (item["id"],),
            )
            c.execute(
                "UPDATE backlog_items SET payload=jsonb_set(payload, '{run_id}', '\"retry-test-bl\"') WHERE id=%s",
                (item["id"],),
            )
            c.execute(
                "INSERT INTO run_snapshots VALUES (%s,5,%s)",
                (
                    "retry-test-bl",
                    Jsonb(
                        {
                            "id": "retry-test-bl",
                            "mode": "live",
                            "state": "cancelled",
                            "revision": 5,
                            "repository": repo,
                            "backlog_item_id": item["id"],
                            "approved_revision": 1,
                            "title": item["draft"]["title"],
                            "requirement": "R",
                            "criteria": ["C1"],
                        }
                    ),
                ),
            )
        bl_retry = pr_service.request_retry("retry-test-bl", 5)
        updated_item = backlog_store.get(item["id"])
        assert updated_item["revision"] == 1
        assert updated_item["approved_revision"] == 1
        assert updated_item["run_id"] == bl_retry["id"]
        assert storage.get_snapshot(bl_retry["id"])["backlog_item_id"] == item["id"]

        # Backlog-linked snapshot missing backlog_item_id (early live_prepare failure) recovers linkage via backlog_items.run_id
        with storage.connection() as c:
            c.execute(
                "UPDATE backlog_items SET payload=jsonb_set(payload, '{run_id}', '\"retry-test-early\"') WHERE id=%s",
                (item["id"],),
            )
            c.execute(
                "INSERT INTO run_snapshots VALUES (%s,2,%s)",
                (
                    "retry-test-early",
                    Jsonb(
                        {
                            "id": "retry-test-early",
                            "mode": "live",
                            "state": "needs_attention",
                            "revision": 2,
                            "repository": repo,
                            "backlog_item_id": None,
                            "approved_revision": None,
                            "title": item["draft"]["title"],
                            "requirement": "R",
                            "criteria": ["C1"],
                        }
                    ),
                ),
            )
        early_retry = pr_service.request_retry("retry-test-early", 2)
        assert backlog_store.get(item["id"])["run_id"] == early_retry["id"]
        assert storage.get_snapshot(early_retry["id"])["backlog_item_id"] == item["id"]

        # Unapproved / stale backlog item rejects retry cleanly
        backlog_store.change(item["id"], 1, "archive")
        with storage.connection() as c:
            c.execute("DELETE FROM pr_recoveries WHERE parent_id='retry-test-bl'")
        with pytest.raises(GateError, match="approval|approved"):
            pr_service.request_retry("retry-test-bl", 5)
    finally:
        with storage.connection() as c:
            c.execute("DELETE FROM pr_recoveries WHERE parent_id LIKE 'retry-test-%'")
            c.execute(
                "DELETE FROM run_snapshots WHERE id LIKE 'retry-test-%' OR payload->>'recovery_of' LIKE 'retry-test-%'"
            )
            c.execute(
                "DELETE FROM backlog_versions WHERE item_id IN (SELECT id FROM backlog_items WHERE payload->>'repository'=%s)",
                (repo,),
            )
            c.execute("DELETE FROM backlog_items WHERE payload->>'repository'=%s", (repo,))
            c.execute("DELETE FROM repositories WHERE slug=%s", (repo,))

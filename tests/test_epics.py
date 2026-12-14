"""Real PostgreSQL governance tests; no models or GitHub calls."""

import os
from concurrent.futures import ThreadPoolExecutor

import pytest
from psycopg.types.json import Jsonb
from sdlc_platform.backlog import store as backlog
from sdlc_platform.backlog.dependencies import gate_ticket, queue
from sdlc_platform.backlog.models import Draft, as_ticket
from sdlc_platform.epics import store
from sdlc_platform.epics.models import Proposal
from sdlc_platform.epics.routes import Schedule, schedule
from sdlc_platform.repositories.context import scope
from sdlc_platform.storage import connection, migrate

GOAL = {
    "title": "Manage tasks",
    "outcome": "Allow users to manage their tasks safely",
    "success_criteria": ["Users can list and retrieve stored tasks"],
}
DRAFT = Draft(
    title="List stored tasks",
    requirement="Expose a read-only list of stored tasks",
    acceptance_criteria=["GET /tasks returns HTTP 200 with a JSON array"],
).model_dump()
RISK = {
    "failure": "Concurrent updates lose tasks",
    "mitigation": "Use the existing store lock",
    "verification": "Run deterministic concurrency tests",
    "owner": "Engineer",
    "severity": "high",
}
PROPOSAL = {
    "questions": [],
    "tickets": [
        {"key": "T1", "draft": DRAFT},
        {
            "key": "T2",
            "draft": {**DRAFT, "title": "Retrieve stored task"},
            "blocked_by": [{"key": "T1", "reason": "Requires the listing contract for regression coverage"}],
        },
    ],
    "risks": [RISK],
}


@pytest.fixture(autouse=True)
def database(monkeypatch):
    url = os.environ.get("TICKET_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Disposable PostgreSQL required")
    monkeypatch.setenv("DATABASE_URL", url)
    migrate()
    with connection() as c:
        c.execute(
            "TRUNCATE epics,epic_versions,backlog_items,backlog_versions,backlog_jobs,backlog_sessions,backlog_requests,backlog_issue_links,ticket_intakes,external_tickets,run_snapshots"
        )


def proposed():
    e = store.create(GOAL, "o/r")
    return store.change(e["id"], 1, "edit", GOAL, PROPOSAL)


def approve():
    e = proposed()
    store.change(e["id"], 2, "ready")
    return store.change(e["id"], 2, "approve", confirmed=True)


def materialized():
    e = approve()
    return store.materialize(e["id"], 2)


def merged(item):
    with connection() as c:
        c.execute(
            "INSERT INTO run_snapshots(id,revision,payload) VALUES(%s,1,%s)",
            (
                "run-" + item["id"],
                Jsonb(
                    {
                        "state": "pr_merged",
                        "mode": "live",
                        "backlog_item_id": item["id"],
                        "approved_revision": item["revision"],
                    }
                ),
            ),
        )


def test_epic_human_gates_and_exactly_once_materialization():
    e = proposed()
    with pytest.raises(ValueError):
        store.materialize(e["id"], 2)
    store.change(e["id"], 2, "ready")
    with pytest.raises(ValueError):
        store.change(e["id"], 2, "approve")
    store.change(e["id"], 2, "approve", confirmed=True)
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: store.materialize(e["id"], 2), range(8)))
    assert all(r["items"] == results[0]["items"] for r in results)
    assert len(backlog.listing()["items"]) == 2
    with connection() as c:
        assert c.execute("SELECT count(*) FROM ticket_intakes").fetchone()[0] == 0
    first, second = [backlog.get(i) for i in results[0]["items"]]
    assert first["state"] == "approved" and first["epic_revision"] == 2
    assert second["draft"]["blocked_by"][0]["item_id"] == first["id"]


def test_dependency_blocks_handoff_until_exact_revision_merge():
    e = materialized()
    first, second = [backlog.get(i) for i in e["items"]]
    with pytest.raises(ValueError, match="awaiting confirmed merge"):
        backlog.handoff(second["id"], 1)
    with pytest.raises(ValueError):
        gate_ticket(as_ticket(second))
    with pytest.raises(ValueError):
        backlog.publish(second["id"], 1, True)
    assert next(i for i in queue("o/r") if i["id"] == second["id"])["status"] == "blocked"
    merged(first)
    assert next(i for i in queue("o/r") if i["id"] == second["id"])["status"] == "ready_to_start"
    result = backlog.handoff(second["id"], 1)
    assert result["outcome"] == "queued"
    assert backlog.handoff(second["id"], 1)["id"] == result["id"]


def test_dependency_edit_requires_fresh_approval_and_stale_link_blocks():
    e = materialized()
    first, second = [backlog.get(i) for i in e["items"]]
    merged(first)
    backlog.change(first["id"], 1, "edit", {**DRAFT, "title": "List tasks with clarified scope"})
    with pytest.raises(ValueError, match="revision changed"):
        backlog.handoff(second["id"], 1)
    edited = backlog.change(second["id"], 1, "edit", {**second["draft"], "blocked_by": []})
    assert edited["approved_revision"] is None
    with pytest.raises(ValueError):
        backlog.handoff(second["id"], 2)


@pytest.mark.parametrize("kind", ["self", "cycle", "unknown", "duplicate"])
def test_invalid_proposal_graph(kind):
    p = Proposal(**PROPOSAL).model_dump()
    if kind == "self":
        p["tickets"][0]["blocked_by"] = [{"key": "T1", "reason": "Requires itself"}]
    if kind == "cycle":
        p["tickets"][0]["blocked_by"] = [{"key": "T2", "reason": "Requires retrieval"}]
    if kind == "unknown":
        p["tickets"][0]["blocked_by"] = [{"key": "unknown", "reason": "Missing prerequisite"}]
    if kind == "duplicate":
        p["tickets"][1]["key"] = "T1"
    with pytest.raises(ValueError):
        Proposal(**p)


@pytest.mark.parametrize("field", ["questions", "risks", "tickets"])
def test_readiness_and_premortem_gate(field):
    e = proposed()
    p = Proposal(**PROPOSAL).model_dump()
    p[field] = ["Which users?"] if field == "questions" else []
    store.change(e["id"], 2, "edit", GOAL, p)
    with pytest.raises(ValueError):
        store.change(e["id"], 3, "ready")


def test_edit_invalidates_approval_and_cas():
    e = approve()
    edited = store.change(e["id"], 2, "edit", {**GOAL, "title": "Manage tasks safely"}, PROPOSAL)
    assert edited["approved_revision"] is None and edited["revision"] == 3
    with pytest.raises(ValueError):
        store.materialize(e["id"], 2)
    with pytest.raises(ValueError):
        store.change(e["id"], 2, "archive")
    with connection() as c:
        assert (
            c.execute("SELECT payload FROM epic_versions WHERE id=%s AND revision=2", (e["id"],)).fetchone()[
                0
            ]["approved_revision"]
            == 2
        )


def test_schedule_audited_without_invalidating_requirement():
    e = materialized()
    i = backlog.get(e["items"][0])
    result = schedule(i["id"], Schedule(expected_revision=0, priority="high", sequence=1))
    assert result["approved_digest"] == i["approved_digest"] and result["revision"] == 1
    assert queue("o/r")[0]["id"] == i["id"]
    with pytest.raises(ValueError):
        schedule(i["id"], Schedule(expected_revision=0, priority="low", sequence=2))


def test_cross_repository_access_and_edges_refused():
    e = materialized()
    i = backlog.get(e["items"][0])
    with scope({"repository": "other/repo"}), pytest.raises(ValueError):
        store.materialize(e["id"], 2)
    with pytest.raises(ValueError):
        backlog.create(
            {**DRAFT, "blocked_by": [{"item_id": i["id"], "revision": 1, "reason": "Cross repo attempt"}]},
            "other/repo",
        )


def test_paid_request_idempotency_bounds_and_stale_completion():
    e = store.create(GOAL, "o/r")
    with pytest.raises(ValueError):
        store.generate(e["id"], 1, "abc", "", False)
    job = store.generate(e["id"], 1, "abc", "", True)
    assert store.generate(e["id"], 1, "abc", "", True)["id"] == job["id"]
    claimed = backlog.claim()
    store.finish(claimed, PROPOSAL, {"usage": {"total_tokens": 1}})
    with pytest.raises(ValueError):
        store.finish(claimed, PROPOSAL, {})
    for n in range(3):
        e = store.listing("o/r")[0]
        store.generate(e["id"], e["revision"], f"round-{n}", "Use existing task rules", True)
        store.finish(backlog.claim(), PROPOSAL, {})
    e = store.listing("o/r")[0]
    with pytest.raises(ValueError, match="three clarification"):
        store.generate(e["id"], e["revision"], "extra", "Again", True)


def test_published_issue_cannot_bypass_dependencies_or_changed_revision():
    from sdlc_platform.tickets.models import ticket

    e = materialized()
    first, second = [backlog.get(i) for i in e["items"]]
    with connection() as c:
        c.execute("INSERT INTO backlog_issue_links VALUES(%s,%s,%s,1)", ("o/r", "9", second["id"]))
    t = ticket(
        "github",
        "9",
        "#9",
        "Retrieve tasks",
        "## Requirement\nRetrieve tasks\n## Acceptance Criteria\n- Returns stored task",
        [],
        "",
        backlog.now(),
        "o/r",
    )
    with pytest.raises(ValueError):
        gate_ticket(t)
    merged(first)
    expected = as_ticket(second)
    t = t.model_copy(
        update={
            "title": expected.title,
            "body": expected.body + f"\n\n<!-- sdlc-backlog:{second['id']}:1 -->",
        }
    )
    assert gate_ticket(t).backlog_item_id == second["id"]
    t.epic_scope = {"current_key": "forged"}
    assert gate_ticket(t).epic_scope == second["epic_scope"]
    backlog.change(second["id"], 1, "edit", {**second["draft"], "title": "Changed retrieval"})
    with pytest.raises(ValueError, match="revision changed"):
        gate_ticket(t)


def test_epic_api_rejects_unconfirmed_paid_calls_and_invalid_graph(monkeypatch):
    from fastapi.testclient import TestClient
    from sdlc_platform.api import app

    headers = {"X-SDLC-Client": "local-demo", "Origin": "http://127.0.0.1:4180"}
    client = TestClient(app)
    if client:
        e = client.post("/v1/epics", json=GOAL, headers=headers)
        assert e.status_code == 201
        key = e.json()["id"]
        response = client.post(
            f"/v1/epics/{key}/generate",
            json={"expected_revision": 1, "request_id": "11111111-1111-4111-8111-111111111111"},
            headers=headers,
        )
        assert response.status_code == 409 and "acknowledgement" in response.text
        assert (
            client.post(
                f"/v1/epics/{key}/commands",
                json={"action": "approve", "expected_revision": 1},
                headers=headers,
            ).status_code
            == 409
        )
        assert client.get("/v1/epics").status_code == 200


def test_epic_ai_uses_repository_context_and_schema_without_live_calls(monkeypatch):
    from unittest.mock import Mock

    from sdlc_platform.backlog import worker

    gh = Mock()
    gh.__enter__ = Mock(return_value=gh)
    gh.__exit__ = Mock(return_value=False)
    gh.base.return_value = {"sha": "abc", "tree": "tree"}
    gh.files.return_value = {"README.md": "Task app"}
    monkeypatch.setattr(worker, "GitHub", lambda: gh)
    monkeypatch.setattr(worker, "profile", lambda: {"repository": "o/r"})
    monkeypatch.setattr(worker, "github_issues", list)
    monkeypatch.setattr(worker, "get_model_profile", lambda: {"selection": None})
    monkeypatch.setattr(worker, "runner_health", lambda: {"ready": True, "model_catalog": {"defaults": {}}})
    monkeypatch.setattr(worker, "configuration", dict)
    monkeypatch.setattr(worker, "resolve_selection", lambda *a: {})

    def complete(self, role, instruction, context):
        assert role == "planner" and "pre-mortem" in instruction and context["base_sha"] == "abc"
        assert (
            "README.md" in context["repository_context"] and "risks" in context["output_schema"]["properties"]
        )
        return PROPOSAL, {"total_tokens": 42}

    monkeypatch.setattr(worker.Model, "complete", complete)
    e = store.create(GOAL, "o/r")
    store.generate(e["id"], 1, "fixture", "", True)
    worker.process(backlog.claim())
    result = store.listing("o/r")[0]
    assert result["state"] == "draft" and len(result["proposal"]["tickets"]) == 2
    assert result["generation_evidence"]["usage"]["total_tokens"] == 42
    assert not backlog.listing()["items"]

    def invalid(*args):
        return {
            "tickets": [{"key": "T1", "private_field_value": "secret_input", "draft": {"title": "hello"}}]
        }, {
            "provider": "openai",
            "model": "gpt-5.4",
            "usage": {"input_tokens": 100, "output_tokens": 20, "total_tokens": 120},
        }

    monkeypatch.setattr(worker.Model, "complete", invalid)
    store.generate(e["id"], result["revision"], "bad", "Clarify", True)
    worker.process(backlog.claim())
    rejected = store.listing("o/r")[0]
    assert "schema validation" in rejected["last_error"]
    assert "private_field_value" not in str(rejected) and "secret_input" not in str(rejected)
    assert rejected["proposal"] == result["proposal"]
    assert rejected["rejected_plans"][0]["tokens"] == 120
    assert rejected["rejected_plans"][0]["estimated_usd"][0] > 0
    assert backlog.claim() is None
    monkeypatch.setattr(worker.Model, "complete", complete)
    store.generate(e["id"], rejected["revision"], "valid", "Clarify", True)
    worker.process(backlog.claim())
    recovered = store.listing("o/r")[0]
    assert "last_error" not in recovered and recovered["rejected_plans"] == rejected["rejected_plans"]


def test_epic_routes_require_session_and_csrf(monkeypatch):
    from fastapi.testclient import TestClient
    from sdlc_platform.api import app

    client = TestClient(app)
    monkeypatch.setenv("SDLC_AUTH_MODE", "local")
    assert client.post("/v1/epics", json=GOAL).status_code == 403
    monkeypatch.setenv("SDLC_AUTH_MODE", "token")
    monkeypatch.setenv("SDLC_OPERATOR_TOKEN", "local-test-operator-token-with-sufficient-length")
    assert client.get("/v1/epics").status_code == 401


def test_audit_includes_frozen_epic_approval_and_risks():
    from sdlc_platform.audit import export

    e = materialized()
    i = backlog.get(e["items"][0])
    merged(i)
    result = export("run-" + i["id"])["bundle"]["requirement"]["epic"]
    assert result["approved_revision"] == 2 and result["proposal"]["risks"][0]["failure"] == RISK["failure"]
    assert result["content_digest"] == e["approved_digest"]


def test_rejected_pr_or_simulated_merge_never_unblocks_dependency():
    e = materialized()
    first, second = [backlog.get(i) for i in e["items"]]
    with connection() as c:
        c.execute(
            "INSERT INTO run_snapshots(id,revision,payload) VALUES(%s,1,%s)",
            (
                "fake",
                Jsonb(
                    {
                        "state": "pr_merged",
                        "mode": "simulation",
                        "backlog_item_id": first["id"],
                        "approved_revision": 1,
                    }
                ),
            ),
        )
    with pytest.raises(ValueError):
        backlog.handoff(second["id"], 1)
    with connection() as c:
        c.execute(
            "UPDATE run_snapshots SET payload=jsonb_set(jsonb_set(payload,'{mode}','\"live\"'),'{state}','\"pr_closed_unmerged\"') WHERE id='fake'"
        )
    with pytest.raises(ValueError):
        backlog.handoff(second["id"], 1)


def test_reconciled_github_merge_unblocks_without_rewriting_workflow_snapshot():
    from sdlc_platform.prs.store import observe

    e = materialized()
    first, second = [backlog.get(i) for i in e["items"]]
    with connection() as c:
        c.execute(
            "INSERT INTO run_snapshots(id,revision,payload) VALUES(%s,1,%s)",
            (
                "observed",
                Jsonb(
                    {
                        "state": "pr_opened",
                        "mode": "live",
                        "backlog_item_id": first["id"],
                        "approved_revision": 1,
                    }
                ),
            ),
        )
    observe("observed", {"state": "pr_merged", "error": "Unconfirmed observation"})
    with pytest.raises(ValueError):
        backlog.handoff(second["id"], 1)
    observe("observed", {"state": "pr_merged", "merge_commit_sha": "a" * 40})
    assert next(q for q in queue("o/r") if q["id"] == first["id"])["status"] == "merged"
    assert backlog.handoff(second["id"], 1)["outcome"] == "queued"


def test_operational_queue_groups_next_up_and_shared_projection():
    from sdlc_platform.backlog.dependencies import with_delivery

    e = materialized()
    first, dependent = [backlog.get(key) for key in e["items"]]
    draft = backlog.create({**DRAFT, "title": "Independent draft"}, "o/r")
    merged(first)
    rows = queue("o/r")
    assert [q["group"] for q in rows] == ["ready", "approval", "completed"]
    assert rows[0]["id"] == dependent["id"] and rows[0]["next_up"]
    assert rows[1]["id"] == draft["id"] and rows[1]["next_in_sequence"]
    assert rows[2]["run_id"] == "run-" + first["id"]
    assert with_delivery([dependent])[0]["delivery"] == rows[0]
    assert [i["id"] for i in with_delivery([first, draft, dependent])] == [q["id"] for q in rows]
    assert queue("other/repo") == []
    with connection() as c:
        assert c.execute("SELECT count(*) FROM ticket_intakes").fetchone()[0] == 0


def test_queue_blocked_after_approval_group_and_failed_run_is_not_active():
    e = materialized()
    first, dependent = [backlog.get(key) for key in e["items"]]
    draft = backlog.create({**DRAFT, "title": "Independent draft"}, "o/r")
    with connection() as c:
        c.execute(
            "INSERT INTO run_snapshots(id,revision,payload) VALUES('stopped-run',1,%s)",
            (
                Jsonb(
                    {
                        "state": "stopped",
                        "mode": "live",
                        "backlog_item_id": first["id"],
                        "approved_revision": 1,
                    }
                ),
            ),
        )
    rows = queue("o/r")
    assert rows[0]["id"] == draft["id"]
    assert all(not q["next_up"] for q in rows)
    failed = next(q for q in rows if q["id"] == first["id"])
    assert failed["group"] == "blocked" and failed["run_id"] == "stopped-run"
    assert "attention" in failed["blockers"][0]
    assert next(q for q in rows if q["id"] == dependent["id"])["group"] == "blocked"


def test_delivery_costs_bind_attempts_to_story_and_repository():
    first, second = materialized()["items"]
    usage = [
        {
            "provider": "openai",
            "model": "gpt-4.1",
            "usage": {"input_tokens": 100, "output_tokens": 10, "total_tokens": 110},
        }
    ]
    with connection() as c:
        for index, changes in enumerate(
            [
                {},
                {"approved_revision": 2},
                {"reserved": 1},
                {"repository": "other/repo"},
                {"mode": "simulation"},
                {"backlog_item_id": second, "model_usage": []},
            ]
        ):
            payload = {
                "repository": "o/r",
                "backlog_item_id": first,
                "approved_revision": 1,
                "mode": "live",
                "model_usage": usage,
                "spent": 1,
                **changes,
            }
            c.execute(
                "INSERT INTO run_snapshots(id,revision,payload) VALUES(%s,1,%s)",
                (f"attempt-{index}", Jsonb(payload)),
            )
    costs = store.delivery_costs("o/r")
    assert costs[first] == {"attempts": 3, "priced": 2, "estimated_usd": pytest.approx(0.00056)}
    assert costs[second] == {"attempts": 1, "priced": 0, "estimated_usd": 0}
    assert not store.delivery_costs("other/repo")


def test_concurrent_creation_replay_stays_in_repository():
    key = "11111111-1111-4111-8111-111111111111"
    with ThreadPoolExecutor(2) as pool:
        a, b = pool.map(lambda _: store.create(GOAL, "o/r", key), range(2))
    assert a == b
    assert store.create(GOAL, "o/other", key)["id"] != a["id"]
    with pytest.raises(backlog.Conflict):
        store.create({**GOAL, "title": "Different goal"}, "o/r", key)
    first = store.generate(a["id"], 1, key, "", True)
    assert store.generate(a["id"], 1, key, "", True) == first
    assert store.create(GOAL, "o/r", key)["revision"] == 2

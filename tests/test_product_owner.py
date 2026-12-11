"""Product acceptance uses real PostgreSQL and deterministic fixtures, never models."""

import os
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb
from sdlc_platform import product_owner as po
from sdlc_platform.api import app
from sdlc_platform.backlog import store as backlog
from sdlc_platform.backlog.dependencies import queue
from sdlc_platform.epics import store as epics
from sdlc_platform.storage import connection, migrate, save_snapshot
from test_epics import GOAL, PROPOSAL


@pytest.fixture(autouse=True)
def db(monkeypatch):
    url = os.environ.get("TICKET_TEST_DATABASE_URL")
    assert url, "Use a disposable test database"
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("SDLC_AUTH_MODE", "local")
    migrate()
    with connection() as c:
        c.execute(
            "TRUNCATE product_projects,epic_delivery,epics,epic_versions,backlog_items,backlog_versions,backlog_jobs,ticket_intakes,run_snapshots,pr_observations"
        )
    yield
    with connection() as c:
        c.execute("TRUNCATE product_projects,epic_delivery")


def materialized(repo="o/r"):
    e = epics.create(GOAL, repo)
    epics.change(e["id"], 1, "edit", GOAL, PROPOSAL)
    epics.change(e["id"], 2, "ready")
    epics.change(e["id"], 2, "approve", confirmed=True)
    return epics.materialize(e["id"], 2)


def view(key):
    return next(e for e in po.read()["epics"] if e["id"] == key)


def command(e, **kw):
    return po.Decision(
        action="close",
        expected_digest=e["snapshot_digest"],
        confirmed=True,
        summary="Product owner verified the intended behavior",
        accepted_criteria=[0],
        **kw,
    )


def merge(t, key=None, state="pr_merged", mode="live", revision=None):
    save_snapshot(
        {
            "id": key or "run-" + t["id"],
            "revision": 1,
            "state": state,
            "mode": mode,
            "repository": t["repository"],
            "backlog_item_id": t["id"],
            "approved_revision": revision or t["revision"],
            "title": t["draft"]["title"],
            "events": [],
        }
    )


def test_project_cross_repo_assignment_cas_and_duplicate_rejection():
    a, b = materialized(), materialized("other/repo")
    data = po.Project(
        title="Customer workflow",
        outcome="Make task delivery reliable",
        owner="Product owner",
        epic_ids=[a["id"], b["id"]],
    ).model_dump()
    p = po.project_save(data)
    assert len(po.read()["projects"]) == 1 and not po.read()["unassigned_epic_ids"]
    with pytest.raises(backlog.Conflict):
        po.project_save(data)
    with pytest.raises(backlog.Conflict):
        po.project_save(data, p["id"], 99)
    with pytest.raises(backlog.Conflict):
        po.project_save({**data, "epic_ids": ["missing"]}, p["id"], 1)
    with pytest.raises(backlog.Conflict):
        po.project_save({**data, "epic_ids": [a["id"], a["id"]]}, p["id"], 1)
    assert po.project_save({**data, "epic_ids": [a["id"]]}, p["id"], 1)["revision"] == 2
    assert po.read()["unassigned_epic_ids"] == [b["id"]]


def test_close_reopen_history_and_story_execution_gates():
    e = materialized()
    items = [backlog.get(k) for k in e["items"]]
    for t in items:
        merge(t)
    v = view(e["id"])
    assert v["state"] == "ready_for_closure"
    assert any(d["kind"] == "close_epic" for d in po.read()["decisions"])
    result = po.decide(e["id"], command(v))
    assert result["state"] == "closed" and result["history"][0]["actor"]["label"]
    with pytest.raises(backlog.Conflict):
        backlog.change(items[0]["id"], 1, "edit", items[0]["draft"])
    with pytest.raises(backlog.Conflict):
        backlog.handoff(items[0]["id"], 1)
    with pytest.raises(backlog.Conflict):
        backlog.publish(items[0]["id"], 1, False)
    assert epics.listing("o/r")[0]["delivery"]["state"] == "closed"
    with pytest.raises(backlog.Conflict):
        po.decide(e["id"], command(v))
    current = view(e["id"])
    with pytest.raises(backlog.Conflict):
        po.decide(e["id"], command(current))
    reopened = po.decide(
        e["id"],
        po.Decision(
            action="reopen",
            expected_digest=current["snapshot_digest"],
            confirmed=True,
            summary="Additional customer validation is required",
        ),
    )
    assert reopened["state"] == "open" and len(reopened["history"]) == 2
    edited = backlog.change(items[0]["id"], 1, "edit", items[0]["draft"])
    assert edited["revision"] == 2 and edited["approved_revision"] is None
    assert view(e["id"])["completed"] == 1


@pytest.mark.parametrize("change", ["criteria", "unconfirmed", "summary", "deferral"])
def test_acceptance_requires_explicit_success_criteria_and_deferrals(change):
    e = materialized()
    v = view(e["id"])
    params = command(
        v, deferred={t["id"]: "Deferred to the next release with a follow-up ticket" for t in v["stories"]}
    ).model_dump()
    if change == "criteria":
        params["accepted_criteria"] = []
    if change == "unconfirmed":
        params["confirmed"] = False
    if change == "summary":
        params["deferred"][v["stories"][0]["id"]] = "short"
    if change == "deferral":
        params["deferred"] = {}
    with pytest.raises(backlog.Conflict):
        po.decide(e["id"], po.Decision(**params))


def test_deferred_work_is_not_completed_and_closed_queue_cannot_start():
    e = materialized()
    v = view(e["id"])
    result = po.decide(
        e["id"],
        command(
            v,
            deferred={t["id"]: "Explicitly deferred to a documented follow-up release" for t in v["stories"]},
        ),
    )
    assert result["state"] == "closed" and view(e["id"])["completed"] == 0
    assert all(not t["can_start"] for t in queue("o/r"))
    assert not po.read()["decisions"]


@pytest.mark.parametrize("state", ["planning", "awaiting_plan_approval", "merge_unconfirmed"])
def test_active_or_ambiguous_work_blocks_close_and_cancel(state):
    e = materialized()
    t = backlog.get(e["items"][0])
    merge(t, state=state)
    v = view(e["id"])
    assert not v["closure_available"]
    with pytest.raises(backlog.Conflict):
        po.decide(e["id"], command(v))
    with pytest.raises(backlog.Conflict):
        po.decide(
            e["id"],
            po.Decision(
                action="cancel",
                expected_digest=v["snapshot_digest"],
                confirmed=True,
                summary="The project direction has changed",
            ),
        )


def test_draft_cancellation_generation_block_and_reopening():
    e = epics.create(GOAL, "o/r")
    v = view(e["id"])
    with pytest.raises(backlog.Conflict):
        po.decide(e["id"], command(v))
    with pytest.raises(backlog.Conflict):
        po.decide(
            e["id"],
            po.Decision(
                action="reopen",
                expected_digest=v["snapshot_digest"],
                confirmed=True,
                summary="Not a valid reopening yet",
            ),
        )
    with connection() as c:
        c.execute(
            "INSERT INTO backlog_jobs(id,kind,payload,status) VALUES('ai','epic_ai',%s,'pending')",
            (Jsonb({"epic_id": e["id"]}),),
        )
    v = view(e["id"])
    with pytest.raises(backlog.Conflict):
        po.decide(
            e["id"],
            po.Decision(
                action="cancel",
                expected_digest=v["snapshot_digest"],
                confirmed=True,
                summary="Do not cancel an ongoing generation",
            ),
        )
    with connection() as c:
        c.execute("DELETE FROM backlog_jobs")
    v = view(e["id"])
    result = po.decide(
        e["id"],
        po.Decision(
            action="cancel",
            expected_digest=v["snapshot_digest"],
            confirmed=True,
            summary="Business priorities changed this week",
        ),
    )
    assert result["state"] == "cancelled"
    with pytest.raises(backlog.Conflict):
        epics.change(e["id"], 1, "archive")


def test_simulation_old_revision_and_pr_observation_do_not_fabricate_completion():
    e = materialized()
    a, b = [backlog.get(k) for k in e["items"]]
    merge(a, mode="simulation")
    merge(b, revision=99)
    assert view(e["id"])["completed"] == 0
    merge(a, key="live-current", state="pr_opened")
    with connection() as c:
        c.execute(
            "INSERT INTO pr_observations(run_id,payload) VALUES('live-current',%s)",
            (Jsonb({"state": "pr_merged", "merge_sha": "verified"}),),
        )
    assert view(e["id"])["completed"] == 1
    stale = view(e["id"])
    merge(b)
    with pytest.raises(backlog.Conflict):
        po.decide(e["id"], command(stale))


@pytest.mark.parametrize("status", ["queued", "dispatching", "started"])
def test_pending_intake_blocks_acceptance_and_draft_decisions_are_visible(status):
    e = materialized()
    t = backlog.get(e["items"][0])
    with connection() as c:
        c.execute(
            "INSERT INTO ticket_intakes(id,repository,provider,external_id,content_digest,ticket,source,config_revision,status) VALUES('pending','o/r','backlog','x','d',%s,'manual',1,%s)",
            (Jsonb({"backlog_item_id": t["id"]}), status),
        )
    assert not view(e["id"])["closure_available"]
    loose = backlog.create({**t["draft"], "blocked_by": []}, "o/r")
    backlog.change(loose["id"], 1, "ready")
    assert any(d["id"] == loose["id"] and d["kind"] == "approve_ticket" for d in po.read()["decisions"])
    assert po.read()["standalone_stories"][0]["id"] == loose["id"]
    d = epics.create(GOAL, "o/r")
    epics.change(d["id"], 1, "edit", GOAL, {**PROPOSAL, "questions": ["Which customers?"]})
    assert any(i["kind"] == "clarify_epic" for i in po.read()["decisions"])
    epics.change(d["id"], 2, "edit", GOAL, PROPOSAL)
    epics.change(d["id"], 3, "ready")
    assert any(i["kind"] == "approve_epic" for i in po.read()["decisions"])


def test_concurrent_closure_has_one_winner():
    e = materialized()
    v = view(e["id"])
    cmd = command(v, deferred={t["id"]: "Deferred explicitly to the next release" for t in v["stories"]})

    def close():
        try:
            return po.decide(e["id"], cmd)["state"]
        except backlog.Conflict:
            return "stale"

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(lambda _: close(), range(2))) == ["closed", "stale"]


def test_api_auth_csrf_projects_and_closure(monkeypatch):
    client = TestClient(app)
    e = materialized()
    v = view(e["id"])
    headers = {
        "Origin": "http://127.0.0.1:4180",
        "X-SDLC-Client": "local-demo",
        "x-sdlc-repository": "not/a-repo",
    }
    assert client.get("/v1/product-owner", headers=headers).status_code == 200
    data = {
        "title": "A product project",
        "outcome": "Deliver a useful outcome",
        "owner": "Owner",
        "epic_ids": [e["id"]],
    }
    assert client.post("/v1/product-owner/projects", json=data).status_code == 403
    p = client.post("/v1/product-owner/projects", headers=headers, json=data)
    assert p.status_code == 201
    assert (
        client.post(
            "/v1/product-owner/projects/" + p.json()["id"],
            headers=headers,
            json={**data, "expected_revision": 1},
        ).status_code
        == 200
    )
    cmd = command(
        v, deferred={t["id"]: "Explicitly deferred with a tracked follow-up" for t in v["stories"]}
    ).model_dump()
    assert (
        client.post("/v1/product-owner/epics/" + e["id"] + "/decision", headers=headers, json=cmd).status_code
        == 200
    )
    assert (
        client.post("/v1/product-owner/epics/" + e["id"] + "/decision", headers=headers, json=cmd).status_code
        == 409
    )
    monkeypatch.setenv("SDLC_AUTH_MODE", "token")
    monkeypatch.setenv("SDLC_OPERATOR_TOKEN", "test-operator-token-for-owner")
    assert client.get("/v1/product-owner").status_code == 401


def test_recovery_respects_epic_closure_and_poll_timestamp_is_not_stale_evidence():
    from sdlc_platform.live.policy import GateError
    from sdlc_platform.prs import store as prs

    e = materialized()
    t = backlog.get(e["items"][0])
    merge(t, state="pr_opened")
    observation = {"state": "pr_merged", "head": "h1", "base": "b1", "checked_at": "first"}
    prs.observe("run-" + t["id"], observation)
    before = view(e["id"])
    prs.observe("run-" + t["id"], {**observation, "checked_at": "second"})
    assert view(e["id"])["snapshot_digest"] == before["snapshot_digest"]
    po.decide(e["id"], command(before, deferred={e["items"][1]: "Deferred until the next customer review"}))
    request = {"title": "Recovery", "requirement": "Preserve behavior", "criteria": ["works"]}
    with pytest.raises(GateError, match="Reopen the epic"):
        prs.enqueue("run-" + t["id"], {"head": "h1", "base": "b1"}, request, "owner-recovery")
    with connection() as c:
        assert not c.execute("SELECT 1 FROM run_snapshots WHERE id='owner-recovery'").fetchone()


def test_missing_materialized_story_blocks_acceptance():
    e = materialized()
    merge(backlog.get(e["items"][1]))
    with connection() as c:
        c.execute("DELETE FROM backlog_items WHERE id=%s", (e["items"][0],))
    assert not view(e["id"])["closure_available"]
    assert view(e["id"])["state"] == "in_progress"
    assert not any(d["kind"] == "close_epic" for d in po.read()["decisions"])


def test_ticket_side_run_link_blocks_closure_without_revision_evidence():
    epic = materialized()
    item = backlog.get(epic["items"][0])
    item["run_id"] = "older-live-run"
    with connection() as c:
        backlog.write(c, item)
    run = {
        "id": item["run_id"],
        "revision": 1,
        "repository": item["repository"],
        "mode": "live",
        "state": "implementing",
    }
    save_snapshot(run)
    current = view(epic["id"])
    assert not current["closure_available"]
    for action in ("close", "cancel"):
        with pytest.raises(backlog.Conflict, match="Ongoing"):
            po.decide(epic["id"], command(current).model_copy(update={"action": action}))
    assert not po.story_view(item, [{**run, "state": "pr_merged"}], set())["merged"]
    assert not po.story_view(item, [{**run, "repository": "other/repo"}], set())["active"]
    assert not po.story_view(item, [{**run, "backlog_item_id": "other-ticket"}], set())["active"]

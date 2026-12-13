import os
from concurrent.futures import ThreadPoolExecutor

import pytest
from sdlc_platform.backlog import store
from sdlc_platform.backlog.models import Draft, as_ticket
from sdlc_platform.storage import connection, migrate
from sdlc_platform.tickets.broker import fresh_ticket

DRAFT = Draft(
    title="Filter task status",
    requirement="Allow users to filter tasks by status.",
    acceptance_criteria=["Return matching tasks only.", "Reject unsupported status with HTTP 422."],
    out_of_scope="No database changes",
    dependencies="Existing tasks endpoint",
    constraints="Preserve health checks",
).model_dump()


@pytest.fixture(autouse=True)
def database(monkeypatch):
    url = os.environ.get("TICKET_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Disposable PostgreSQL required")
    monkeypatch.setenv("DATABASE_URL", url)
    migrate()
    with connection() as c:
        c.execute(
            "TRUNCATE backlog_items,backlog_versions,backlog_jobs,backlog_sessions,backlog_requests,ticket_config,ticket_intakes,external_tickets,webhook_inbox,live_run_slot,run_snapshots"
        )


def approved():
    i = store.create(DRAFT, "o/r")
    store.change(i["id"], 1, "ready")
    return store.change(i["id"], 1, "approve")


def test_manual_lifecycle_and_revision_invalidation():
    i = approved()
    assert i["state"] == "approved" and i["approved_revision"] == 1
    digest = i["content_digest"]
    edited = store.change(i["id"], 1, "edit", {**DRAFT, "title": "Filter tasks safely"})
    assert edited["revision"] == 2 and edited["approved_revision"] is None and edited["state"] == "draft"
    assert edited["content_digest"] != digest
    with pytest.raises(store.Conflict):
        store.publish(i["id"], 1, False)
    with pytest.raises(store.Conflict):
        store.handoff(i["id"], 2)
    with connection() as c:
        old = c.execute(
            "SELECT payload FROM backlog_versions WHERE item_id=%s AND revision=1", (i["id"],)
        ).fetchone()[0]
        assert old["approved_digest"] == digest


@pytest.mark.parametrize(
    "draft", [Draft().model_dump(), {**DRAFT, "questions": ["Which statuses are valid?"]}]
)
def test_readiness_and_questions_block_approval(draft):
    i = store.create(draft, "o/r")
    with pytest.raises(store.Conflict):
        store.change(i["id"], 1, "ready")
    with pytest.raises(store.Conflict):
        store.change(i["id"], 1, "approve")
    with pytest.raises(store.Conflict):
        store.handoff(i["id"], 1)


@pytest.mark.parametrize("action,state", [("archive", "archived"), ("reject", "rejected")])
def test_terminal_decisions_invalidate_approval(action, state):
    i = approved()
    result = store.change(i["id"], 1, action)
    assert result["state"] == state and result["approved_revision"] is None
    with pytest.raises(store.Conflict):
        store.publish(i["id"], 1, False)


def test_parallel_publish_requests_one_job_and_frozen_options():
    i = approved()
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda _: store.publish(i["id"], 1, False), range(20)))
    assert len({r["id"] for r in results}) == 1
    assert len(store.listing()["jobs"]) == 1
    with pytest.raises(store.Conflict):
        store.publish(i["id"], 1, True)
    with pytest.raises(store.Conflict):
        store.change(i["id"], 1, "edit", DRAFT)


def test_forbidden_preserves_approval_allows_direct_handoff():
    i = approved()
    store.publish(i["id"], 1, False)
    job = store.claim()
    store.finish(job, "forbidden", {"message": "Issues write required"})
    assert store.get(i["id"])["state"] == "approved"
    first = store.handoff(i["id"], 1)
    second = store.handoff(i["id"], 1)
    assert first["id"] == second["id"] and second["outcome"] == "duplicate_ticket"
    with connection() as c:
        t = c.execute("SELECT ticket FROM ticket_intakes").fetchone()[0]
        assert t["backlog_item_id"] == i["id"] and t["approved_revision"] == 1 and t["provider"] == "backlog"
    assert store.get(i["id"])["state"] == "sent_to_sdlc"
    with pytest.raises(store.Conflict):
        store.publish(i["id"], 1, False)


def test_sent_ticket_edit_invalidates_existing_execution(monkeypatch):
    i = approved()
    t = as_ticket(i)
    monkeypatch.setattr("sdlc_platform.tickets.broker.profile", lambda: {"repository": "o/r"})
    assert fresh_ticket(t.model_dump()).content_digest == t.content_digest
    store.handoff(i["id"], 1)
    store.change(i["id"], 1, "edit", {**DRAFT, "requirement": "Different business behavior required."})
    with pytest.raises(ValueError):
        fresh_ticket(t.model_dump())


def test_ai_request_idempotency_and_three_round_limit():
    first = store.ai_idempotent("request", "Improve task filtering", "o/r")
    assert store.ai_idempotent("request", "Improve task filtering", "o/r") == first
    with pytest.raises(store.Conflict):
        store.ai_idempotent("request", "Different idea", "o/r")
    with pytest.raises(store.Conflict):
        store.ai_request("ignored", "o/r", first["session_id"], "Status todo only")
    for n in range(3):
        job = store.claim()
        store.finish(job, "completed", {})
        result = store.ai_request("ignored", "o/r", first["session_id"], f"Answer round {n}")
        assert result["round"] == n + 1
    job = store.claim()
    store.finish(job, "completed", {})
    with pytest.raises(store.Conflict):
        store.ai_request("ignored", "o/r", first["session_id"], "Fourth round")


def test_ai_output_persists_multiple_unapproved_drafts():
    store.ai_request("Improve filtering", "o/r")
    job = store.claim()
    store.finish(
        job,
        "completed",
        {},
        [DRAFT, {**DRAFT, "title": "Filter with missing business rule", "questions": ["Which statuses?"]}],
    )
    items = store.listing()["items"]
    assert len(items) == 2 and {i["state"] for i in items} == {"draft", "needs_clarification"}
    assert all(i["approved_revision"] is None for i in items)


def test_crash_never_repeats_paid_or_publish_job():
    store.ai_request("Improve filtering", "o/r")
    job = store.claim()
    with connection() as c:
        c.execute("UPDATE backlog_jobs SET lease_until=now()-interval '1 second'")
    assert store.claim() is None
    assert store.listing()["jobs"][0]["status"] == "uncertain"
    with pytest.raises(store.Conflict):
        store.reconcile_request(job["id"])


def test_uncertain_publish_only_reconciles_and_keeps_edit_fenced():
    i = approved()
    store.publish(i["id"], 1, False)
    job = store.claim()
    store.finish(job, "uncertain", {})
    with pytest.raises(store.Conflict):
        store.change(i["id"], 1, "edit", DRAFT)
    store.reconcile_request(job["id"])
    recovery = store.claim()
    assert recovery["payload"]["reconcile_only"] is True
    store.finish(recovery, "completed", {"url": "https://github.com/o/r/issues/8", "number": 8})
    assert store.get(i["id"])["state"] == "published"
    assert store.publish(i["id"], 1, False)["status"] == "completed"


def test_worker_denial_and_explicit_retry_preserve_exact_revision(monkeypatch):
    from sdlc_platform.backlog import worker

    i = approved()
    store.publish(i["id"], 1, False)
    monkeypatch.setattr(worker, "profile", lambda: {"repository": "o/r"})
    calls = []

    def deny(*args):
        calls.append("attempt")
        return {"status": "forbidden", "message": "Issues: write required"}

    monkeypatch.setattr(worker.PROVIDERS["github"], "publish_approved", deny)
    worker.process(store.claim())
    assert store.get(i["id"])["state"] == "approved" and store.claim() is None
    store.publish(i["id"], 1, False)
    monkeypatch.setattr(
        worker.PROVIDERS["github"],
        "publish_approved",
        lambda *a: {"status": "completed", "number": 7, "url": "https://github.com/o/r/issues/7"},
    )
    worker.process(store.claim())
    assert store.get(i["id"])["state"] == "published" and calls == ["attempt"]
    new = store.change(i["id"], 1, "edit", DRAFT)
    assert new["revision"] == 2 and "issue" not in new and new["approved_revision"] is None


def test_concurrent_handoff_paths_choose_one():
    i = approved()

    def invoke(action):
        try:
            if action == "publish":
                return store.publish(i["id"], 1, False)
            return store.handoff(i["id"], 1)
        except store.Conflict:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(invoke, ["publish", "handoff"]))
    assert sum(r is not None for r in results) == 1


def test_ai_worker_completion_never_approves_or_starts_run(monkeypatch):
    from sdlc_platform.backlog import worker

    store.ai_idempotent("unique-request", "Add status filtering", "o/r")
    monkeypatch.setattr(
        worker, "draft_with_ai", lambda job: ([DRAFT], {"usage": {"tokens": 0}, "message": "Mocked"})
    )
    worker.process(store.claim())
    assert store.claim() is None
    listing = store.listing()
    assert listing["items"][0]["state"] == "draft" and listing["items"][0]["approved_revision"] is None
    with connection() as c:
        assert c.execute("SELECT count(*) FROM ticket_intakes").fetchone()[0] == 0


def test_approved_version_remains_immutable_after_revocation():
    i = approved()
    store.change(i["id"], 1, "archive")
    assert store.get(i["id"])["approved_revision"] is None
    with connection() as c:
        snapshot = c.execute(
            "SELECT payload FROM backlog_versions WHERE item_id=%s AND revision=1", (i["id"],)
        ).fetchone()[0]
        assert snapshot["approved_revision"] == 1 and snapshot["approved_digest"] == i["content_digest"]
        assert snapshot["state"] == "approved"


def test_direct_handoff_rejects_changed_plan_policy_and_pins_current_policy():
    from sdlc_platform.repositories.context import scope

    item = approved()
    profile = {"repository": "o/r", "plan_approval_mode": "auto_when_clear"}
    with scope(profile):
        with pytest.raises(store.Conflict, match="Plan approval policy changed"):
            store.handoff(item["id"], 1, "manual")
        assert store.get(item["id"])["state"] == "approved"
        result = store.handoff(item["id"], 1, "auto_when_clear")
    with connection() as conn:
        saved = conn.execute(
            "SELECT repository_profile FROM ticket_intakes WHERE id=%s", (result["id"],)
        ).fetchone()
    assert saved == (profile,)


def test_verified_manual_delivery_is_idempotent_and_bound(monkeypatch):
    import asyncio
    from unittest.mock import Mock

    from sdlc_platform import analytics
    from sdlc_platform.backlog.dependencies import blockers, queue
    from sdlc_platform.live.policy import GateError
    from sdlc_platform.prs import reconcile, routes
    from sdlc_platform.prs import store as prs
    from sdlc_platform.repositories.context import scope
    from sdlc_platform.storage import get_snapshot, save_snapshot
    from sdlc_platform.tickets.broker import scoped_operation

    item = approved()
    key = item["id"]
    run = {
        "id": "test-" + key,
        "revision": 6,
        "mode": "live",
        "repository": "o/r",
        "candidate": None,
        "state": "needs_attention",
        "backlog_item_id": key,
        "approved_revision": 1,
        "approved_plan": "digest",
        "plan_digest": "digest",
        "base": "a" * 40,
    }
    save_snapshot(run)
    head = "b" * 40
    marker = "BL-" + key[:8]
    pr = {
        "number": 7,
        "merged": True,
        "merged_at": "2026-12-12T12:00:00Z",
        "merge_commit_sha": "c" * 40,
        "base": {"ref": "main", "repo": {"full_name": "o/r"}},
        "head": {"sha": head, "repo": {"full_name": "o/r"}},
        "body": marker,
    }
    gh = Mock(repo="o/r")
    comparison = {"status": "ahead"}
    gh.call.side_effect = lambda method, path: (
        pr
        if path.startswith("pulls/")
        else comparison
        if path.startswith("compare/")
        else {"object": {"sha": "d" * 40}}
    )
    from contextlib import nullcontext

    monkeypatch.setattr(reconcile, "GitHub", lambda: nullcontext(gh))

    async def broker(request, args):
        return scoped_operation(args)

    monkeypatch.setattr(routes, "broker", broker)

    def link(**extra):
        body = routes.ManualMerge(
            **{"number": 7, "expected_head": head, "expected_revision": 6, "confirmed": True, **extra}
        )
        return asyncio.run(routes.reconcile(run["id"], body, None))

    with scope({"repository": "o/r", "branch": "main"}):
        assert "error" in link(expected_revision=4)
        assert "error" in link(expected_head="a" * 40)
        pr["body"] = marker + " BL-deadbeef"
        assert "error" in link()
        pr["body"] = marker
        comparison["status"] = "diverged"
        assert "error" in link()
        comparison["status"] = "ahead"
        with connection() as c:
            c.execute(
                "UPDATE backlog_items SET payload=jsonb_set(payload,'{approved_revision}','2') WHERE id=%s",
                (key,),
            )
        assert "error" in link()
        with connection() as c:
            store.write(c, item)
        dependent = {"repository": "o/r", "draft": {"blocked_by": [{"item_id": key, "revision": 1}]}}
        with connection() as c:
            assert blockers(c, dependent)
        result = link()
        assert result["state"] == "pr_merged" and link() == result
        assert get_snapshot(run["id"]) == run
        assert prs.overlay(run)["automation_state"] == "needs_attention"
        assert prs.overlay(run)["pr"]["number"] == 7
        assert queue("o/r")[0]["group"] == "completed"
        assert analytics.source()[0][0]["state"] == "pr_merged"
        with connection() as c:
            assert not blockers(c, dependent)
            assert (
                c.execute(
                    "SELECT count(*) FROM governance_events WHERE resource=%s", ("run:" + run["id"],)
                ).fetchone()[0]
                == 1
            )
        with pytest.raises(GateError, match="Retry blocked"):
            prs.enqueue(run["id"], {}, {}, "retry")
        pr["number"] = 8
        assert "error" in link(number=8)
        with connection() as c:
            c.execute("DELETE FROM backlog_items WHERE id=%s", (key,))
        assert "error" in link(number=8)

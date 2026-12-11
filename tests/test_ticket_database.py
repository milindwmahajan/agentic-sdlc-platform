"""Run with TICKET_TEST_DATABASE_URL pointing only to a disposable PostgreSQL database."""

import os
from concurrent.futures import ThreadPoolExecutor

import pytest
from sdlc_platform.storage import connection, migrate
from sdlc_platform.tickets import store
from sdlc_platform.tickets.models import ticket


@pytest.fixture(autouse=True)
def database(monkeypatch):
    url = os.environ.get("TICKET_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Disposable PostgreSQL required: TICKET_TEST_DATABASE_URL")
    monkeypatch.setenv("DATABASE_URL", url)
    migrate()
    with connection() as c:
        c.execute(
            "TRUNCATE ticket_intakes,external_tickets,webhook_inbox,ticket_config,live_run_slot,run_snapshots"
        )


def ready(body_suffix="", labels=None):
    return ticket(
        "github",
        7,
        "#7",
        "Filter tasks",
        "## Requirement\nFilter tasks by status.\n## Acceptance Criteria\n- Return matching tasks."
        + body_suffix,
        labels if labels is not None else ["ready-for-ai"],
        "https://github.com/o/r/issues/7",
        "2026-12-03T10:00:00Z",
        "o/r",
    )


def enable():
    assert store.save_config(
        {"mode": "auto_plan_on_ready_label", "trigger_label": "ready-for-ai", "poll_interval": 60}, 0
    )


def test_default_manual_and_unlabeled_never_queue():
    assert store.observe(ready(), "poll")["outcome"] == "not_triggered"
    enable()
    assert store.observe(ready(labels=[]), "poll")["outcome"] == "not_triggered"
    assert store.list_intakes() == []


def test_racing_poll_and_webhooks_make_one_run():
    enable()

    def deliver(i):
        return store.observe(
            ready(),
            "poll" if i % 2 else "webhook",
            None if i % 2 else {"provider": "github", "id": str(i), "event": "issues", "digest": "same"},
        )

    with ThreadPoolExecutor(max_workers=12) as pool:
        results = list(pool.map(deliver, range(30)))
    assert sum(r["outcome"] == "queued" for r in results) == 1
    assert len(store.list_intakes()) == 1
    assert store.observe(ready(), "manual")["outcome"] == "duplicate_ticket"


def test_delivery_replay_and_conflicting_payload():
    enable()
    delivery = {"provider": "github", "id": "id", "event": "issues", "digest": "one"}
    assert store.observe(ready(), "webhook", delivery)["outcome"] == "queued"
    assert store.observe(ready(), "webhook", delivery)["outcome"] == "duplicate_delivery"
    with pytest.raises(ValueError):
        store.observe(ready(), "webhook", {**delivery, "digest": "different"})
    with connection() as c:
        assert c.execute("SELECT count(*),bool_and(signature_verified) FROM webhook_inbox").fetchone() == (
            1,
            True,
        )


def test_changed_content_distinct_old_delivery_ignored():
    enable()
    original = ready()
    store.observe(original, "poll")
    changed = ready(" Preserve ordering.").model_copy(update={"updated_at": "2026-12-03T11:00:00Z"})
    assert store.observe(changed, "poll")["outcome"] == "queued"
    assert store.observe(original, "poll")["outcome"] == "stale_event"
    assert store.latest(original.model_dump())["content_digest"] == changed.content_digest
    assert len(store.list_intakes()) == 2


def test_not_ready_and_unscoped_recorded_without_runs():
    enable()
    bad = ready().model_copy(update={"acceptance_criteria": []})
    assert (
        store.observe(bad, "webhook", {"provider": "github", "id": "1", "event": "issues", "digest": "one"})[
            "outcome"
        ]
        == "not_ready"
    )
    assert (
        store.observe(
            None, "webhook", {"provider": "linear", "id": "1", "event": "Comment", "digest": "two"}
        )["outcome"]
        == "ignored_event_or_scope"
    )
    assert store.list_intakes() == []


def test_cas_and_claim_lease_survive_restart():
    enable()
    assert (
        store.save_config({"mode": "manual_only", "trigger_label": "ready-for-ai", "poll_interval": 60}, 0)
        is None
    )
    result = store.observe(ready(), "manual")
    claimed = store.claim()
    assert claimed["id"] == result["id"] and store.claim() is None
    with connection() as c:
        c.execute("UPDATE ticket_intakes SET lease_until=now()-interval '1 second'")
    assert store.claim()["id"] == result["id"]
    store.finish(result["id"], "started")
    assert store.claim() is None


def test_concurrent_dispatch_freezes_one_snapshot():
    r = store.observe(ready(), "manual")
    with ThreadPoolExecutor(max_workers=8) as pool:
        snapshots = list(pool.map(lambda n: store.freeze_dispatch(r["id"], {"model": n}), range(16)))
    assert all(s == snapshots[0] for s in snapshots)


def test_delivery_diagnostics_scope_redaction_and_replay(monkeypatch):
    import asyncio

    from sdlc_platform.tickets.routes import deliveries

    monkeypatch.setenv("TICKET_REPOSITORY", "o/r")
    t = ready().model_copy(update={"provider": "jira", "key": "TASK-42"})
    delivery = {"provider": "jira", "id": "delivery", "event": "jira:issue_updated", "digest": "digest"}
    store.observe(t, "webhook", delivery)
    store.observe(t, "webhook", delivery)
    rows = asyncio.run(deliveries())
    assert len(rows) == 1 and rows[0]["key"] == "TASK-42"
    assert rows[0]["outcome"] == "not_triggered" and "disabled" in rows[0]["detail"]
    assert "body" not in rows[0] and "digest" not in rows[0]
    assert store.recent_deliveries("elsewhere/repo") == []

import os
from concurrent.futures import ThreadPoolExecutor

import pytest
from sdlc_platform.prs import store
from sdlc_platform.storage import connection, migrate, save_snapshot


@pytest.fixture(autouse=True)
def database(monkeypatch):
    url = os.environ.get("TICKET_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Disposable PostgreSQL required")
    monkeypatch.setenv("DATABASE_URL", url)
    migrate()
    with connection() as conn:
        conn.execute("TRUNCATE pr_observations,pr_recoveries,run_snapshots,live_run_slot")


def test_reconciliation_is_durable_and_does_not_rewrite_evidence():
    snapshot = {
        "id": "live-fixture",
        "revision": 10,
        "mode": "live",
        "state": "pr_opened",
        "pr": {"number": 2},
        "evidence": [{"candidate": "old"}],
    }
    save_snapshot(snapshot)
    store.observe(snapshot["id"], {"state": "pr_merged", "merge_commit_sha": "new", "merged_at": "now"})
    result = store.overlay(snapshot)
    assert result["state"] == "pr_merged"
    assert result["pr_lifecycle"]["merge_commit_sha"] == "new"
    assert snapshot["state"] == "pr_opened" and result["evidence"] == snapshot["evidence"]
    assert store.open_runs() == []


def test_concurrent_recovery_requests_deduplicate_and_freeze_request():
    observation = {"head": "head", "base": "base"}
    with ThreadPoolExecutor(max_workers=8) as pool:
        ids = list(
            pool.map(
                lambda i: store.enqueue(
                    "parent",
                    observation,
                    {
                        "version": i,
                        "title": "Recovery",
                        "requirement": "Preserve behavior",
                        "criteria": ["works"],
                    },
                    f"live-{i}",
                ),
                range(16),
            )
        )
    assert len(set(ids)) == 1
    rows = store.pending()
    assert len(rows) == 1 and rows[0][0] == ids[0]
    store.started(ids[0])
    assert store.pending() == []
    assert store.enqueue("parent", observation, {"version": 99}, "another") == ids[0]


def test_provider_failure_does_not_report_clean_or_merged():
    state = {"id": "r", "pr": {"number": 1}, "state": "pr_opened"}
    store.observe("r", {"error": "Provider unavailable"})
    assert store.overlay(state)["state"] == "pr_opened"
    assert store.overlay(state)["pr_lifecycle"]["error"]


def test_terminal_observation_excludes_closed_pr_from_background_scan():
    save_snapshot({"id": "r", "revision": 1, "mode": "live", "state": "pr_opened", "pr": {"number": 1}})
    assert len(store.open_runs()) == 1
    store.observe("r", {"state": "pr_closed_unmerged"})
    assert store.open_runs() == []


def test_repeated_checks_and_recovery_preserve_first_blocker_time():
    for state, minute in [
        ("pr_conflicted", "01"),
        ("pr_conflicted", "02"),
        ("pr_open_clean", "03"),
        ("pr_conflicted", "04"),
    ]:
        value = store.observe("pr", {"state": state, "checked_at": f"2026-12-11T00:{minute}:00Z"})
    assert [h["at"] for h in value["blocker_history"]] == ["2026-12-11T00:01:00Z", "2026-12-11T00:04:00Z"]


def test_observation_recovers_legacy_blocker_start():
    from psycopg.types.json import Jsonb

    previous = {"state": "pr_conflicted", "checked_at": "2026-12-11T00:01:00Z"}
    with connection() as conn:
        conn.execute(
            "INSERT INTO pr_observations(run_id,payload) VALUES (%s,%s)", ("legacy", Jsonb(previous))
        )
    clean = store.observe("legacy", {"state": "pr_open_clean", "checked_at": "2026-12-11T00:02:00Z"})
    assert clean["blocker_history"] == [{"state": "pr_conflicted", "at": previous["checked_at"]}]


def test_stale_pr_check_cannot_overwrite_newer_observation():
    newer = {"state": "pr_open_clean", "checked_at": "2026-12-11T00:02:00+00:00"}
    saved = store.observe("overlap", newer)
    assert store.observe("overlap", {"state": "pr_conflicted", "checked_at": "2026-12-11T00:01:00Z"}) == saved
    assert (
        store.overlay({"id": "overlap", "state": "pr_opened", "pr": {"number": 1}})["state"]
        == "pr_open_clean"
    )

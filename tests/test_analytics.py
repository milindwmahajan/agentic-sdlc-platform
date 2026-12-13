from copy import deepcopy
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sdlc_platform import analytics, api
from sdlc_platform.domain import new_state

NOW = datetime(2026, 12, 3, tzinfo=UTC)


def sample():
    return {
        "id": "r",
        "mode": "live",
        "state": "pr_merged",
        "candidate": "sha",
        "cycle": 0,
        "plan_approval": {"digest": "x"},
        "spent": 3,
        "reserved": 1,
        "pr": {"url": "https://github.com/a/b/pull/1"},
        "pr_lifecycle": {"merged_at": "2026-12-02T00:10:00Z"},
        "events": [
            {"state": s, "timestamp": t}
            for s, t in [
                ("planning", "2026-12-02T00:00:00Z"),
                ("awaiting_plan_approval", "2026-12-02T00:01:00Z"),
                ("implementing", "2026-12-02T00:03:00Z"),
                ("verifying", "2026-12-02T00:04:00Z"),
                ("pr_opened", "2026-12-02T00:05:00Z"),
            ]
        ],
        "evidence": [
            {"kind": k, "status": "passed", "tests": 3, "candidate": "sha"}
            for k in ("unit_tests", "regression_tests")
        ],
        "model_usage": [
            {"role": "planner", "model": "test", "provider": "mock", "usage": {"total_tokens": 12}},
            {"role": "tester", "model": "test", "usage": {}},
        ],
    }


def test_modes_deduplicated_merges_and_intervals():
    r = sample()
    simulation = {**r, "id": "s", "mode": "simulation", "state": "reviewed"}
    result = analytics.summarize([r, simulation], [], now=NOW)
    assert result["funnel"][1]["count"] == 1
    assert result["funnel"][-1]["count"] == 1
    assert result["durations"][0]["mean_seconds"] == 180
    assert result["durations"][1]["median_seconds"] == 420
    assert result["quality"]["first_pass_rate"] == 1
    assert result["telemetry"][0]["reported_tokens"] == 12
    assert result["reserved_or_unconfirmed_calls"] == 1
    duplicated = analytics.summarize([r, {**r, "id": "recovery"}], [], now=NOW)
    assert duplicated["funnel"][-1]["count"] == 1
    sim = analytics.summarize([r, simulation], [], mode="simulation", now=NOW)
    assert sim["telemetry"] == [] and sim["completed_call_accounting"] == 0
    assert sim["funnel"][-1] == {"label": "Demos completed", "count": 1}


@pytest.mark.parametrize("minutes", [5, 10, 15, 30, 60])
def test_minute_window_includes_exact_start_and_excludes_older_runs(minutes):
    start = NOW - timedelta(minutes=minutes)
    runs = []
    for instant in (start - timedelta(seconds=1), start, NOW, NOW + timedelta(seconds=1)):
        run = sample()
        run["events"][0]["timestamp"] = instant.isoformat()
        runs.append(run)
    report = analytics.summarize(runs, [], now=NOW, window=f"{minutes}m")
    assert report["funnel"][1]["count"] == 2


def test_windows_unknown_dates_empty_and_stale_evidence():
    r = sample()
    r["events"] = []
    assert analytics.summarize([r], [], now=NOW)["funnel"][1]["count"] == 0
    assert analytics.summarize([r], [], now=NOW, window="all")["undated_runs"] == 1
    assert analytics.summarize([], [], now=NOW)["quality"]["first_pass_rate"] is None
    r = sample()
    r["evidence"][0]["candidate"] = "old"
    r["state"] = "verifying"
    result = analytics.summarize([r], [], now=NOW)
    assert result["quality"]["verified"] == 0
    assert result["quality"]["first_pass_rate"] is None


def test_repairs_review_blocks_and_missing_tokens():
    r = sample()
    r["cycle"] = 2
    r["evidence"].append({"kind": "security_review", "status": "failed"})
    result = analytics.summarize([r], [], now=NOW)
    assert result["quality"]["repair_recoveries"] == 1
    assert result["quality"]["first_pass"] == 0
    assert result["quality"]["review_blocks"] == 1
    assert result["telemetry"][1]["unreported_calls"] == 1
    assert result["telemetry"][1]["reported_tokens"] == 0


def test_open_and_invalid_intervals_not_fabricated():
    r = sample()
    r.pop("pr_lifecycle")
    r["events"][1]["timestamp"] = "bad"
    result = analytics.summarize([r], [], now=NOW)
    assert result["invalid_intervals"] == 1
    assert result["open_intervals"] == 2


def test_snapshot_not_mutated_and_simulation_repository():
    r = sample()
    before = deepcopy(r)
    analytics.summarize([r], [], now=NOW)
    assert r == before
    state = new_state(
        "s",
        {
            "title": "x",
            "requirement": "x",
            "criteria": [],
            "scenario": "success",
            "budget": 20,
            "_repository": "a/b",
        },
    )
    assert state["repository"] == "a/b"


@pytest.mark.parametrize("query", ["mode=both", "scope=unknown", "window=1d"])
def test_api_rejects_invalid_filters(monkeypatch, query):
    monkeypatch.setenv("SDLC_AUTH_MODE", "local")
    monkeypatch.delenv("SDLC_REPOSITORY_REGISTRY", raising=False)
    assert TestClient(api.app).get("/v1/analytics?" + query).status_code == 422


def test_api_scope_and_auth(monkeypatch):
    monkeypatch.setenv("SDLC_AUTH_MODE", "local")
    monkeypatch.delenv("SDLC_REPOSITORY_REGISTRY", raising=False)
    scopes = []
    monkeypatch.setattr(
        analytics, "source", lambda scope, limit=10000: (scopes.append(scope) or [], [], False)
    )
    client = TestClient(api.app)
    assert client.get("/v1/analytics?scope=all&mode=simulation").json()["mode"] == "simulation"
    assert scopes == ["all"]
    monkeypatch.setenv("SDLC_AUTH_MODE", "token")
    monkeypatch.setenv("SDLC_OPERATOR_TOKEN", "test-token-that-is-long-enough")
    monkeypatch.setattr("sdlc_platform.auth.session", lambda request: None)
    assert client.get("/v1/analytics").status_code == 401
    assert client.get("/v1/board?scope=all").status_code == 401


def test_postgres_active_all_scoping_and_readiness(monkeypatch):
    import os

    from psycopg.types.json import Jsonb
    from sdlc_platform.repositories.context import scope
    from sdlc_platform.storage import connection, migrate

    url = os.environ.get("TICKET_TEST_DATABASE_URL")
    assert url, "Disposable PostgreSQL required for analytics scoping"
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("SDLC_AUTH_MODE", "local")
    monkeypatch.delenv("SDLC_REPOSITORY_REGISTRY", raising=False)
    migrate()
    with connection() as c:
        c.execute("DELETE FROM run_snapshots WHERE id LIKE 'analytics-test-%'")
        c.execute("DELETE FROM epics WHERE id LIKE 'analytics-test-%'")
        for slug in ("analytics/one", "analytics/two"):
            r = {**sample(), "id": "analytics-test-" + slug, "repository": slug}
            c.execute("INSERT INTO run_snapshots(id,revision,payload) VALUES (%s,1,%s)", (r["id"], Jsonb(r)))
        c.execute(
            "INSERT INTO pr_recoveries(parent_id,head,base,run_id,request) VALUES (%s,'old','new',%s,'{}')",
            ("analytics-test-analytics/one", "analytics-test-recovery"),
        )
        for epic in (
            {
                "id": "analytics-test-epic-pending",
                "repository": "analytics/two",
                "state": "ready_for_approval",
                "revision": 2,
                "goal": {"title": "Pending Board Epic"},
                "proposal": {"tickets": [{"id": "t1"}, {"id": "t2"}], "questions": [{"id": "q1"}]},
            },
            {
                "id": "analytics-test-epic-done",
                "repository": "analytics/two",
                "state": "materialized",
                "revision": 3,
                "goal": {"title": "Materialized Epic"},
                "proposal": {"tickets": [], "questions": []},
            },
            {
                "id": "analytics-test-epic-other",
                "repository": "analytics/one",
                "state": "draft",
                "revision": 1,
                "goal": {"title": "Other Repo Epic"},
                "proposal": {"tickets": [], "questions": []},
            },
        ):
            c.execute("INSERT INTO epics(id,payload) VALUES (%s,%s)", (epic["id"], Jsonb(epic)))
    try:
        with scope({"repository": "analytics/one"}):
            active, _, _ = analytics.source()
            assert [r["repository"] for r in active] == ["analytics/one"]
            assert active[0]["recovery_run_id"] == "analytics-test-recovery"
            all_runs, _, _ = analytics.source("all")
            assert {"analytics/one", "analytics/two"} <= {r.get("repository") for r in all_runs}
        monkeypatch.setattr(api, "repository_execution", lambda slug: {"repository": slug})
        client = TestClient(api.app)
        result = client.get("/v1/board", headers={"x-sdlc-repository": "analytics/two"})
        assert result.status_code == 200
        assert [r["repository"] for r in result.json()["runs"]] == ["analytics/two"]
        assert result.json()["epics"] == [
            {
                "id": "analytics-test-epic-pending",
                "title": "Pending Board Epic",
                "state": "ready_for_approval",
                "revision": 2,
                "repository": "analytics/two",
                "ticket_count": 2,
                "question_count": 1,
            }
        ]
        all_board = client.get("/v1/board?scope=all", headers={"x-sdlc-repository": "analytics/two"})
        assert all_board.status_code == 200
        assert {"analytics-test-epic-pending", "analytics-test-epic-other"} <= {
            e["id"] for e in all_board.json()["epics"]
        }
        assert "analytics-test-epic-done" not in {e["id"] for e in all_board.json()["epics"]}
        result = client.get("/v1/analytics?window=all", headers={"x-sdlc-repository": "analytics/one"})
        assert result.status_code == 200
        assert result.json()["funnel"][1]["count"] == 1
    finally:
        with connection() as c:
            c.execute("DELETE FROM pr_recoveries WHERE run_id='analytics-test-recovery'")
            c.execute("DELETE FROM run_snapshots WHERE id LIKE 'analytics-test-%'")
            c.execute("DELETE FROM epics WHERE id LIKE 'analytics-test-%'")


def test_v2_analytics_taxonomy_economics_scorecard_trends_and_ledger():
    assert analytics._percentile([], 0.9) is None
    merged_run = {
        **sample(),
        "id": "r-merged",
        "backlog_item_id": "item-a",
        "title": "Add search",
        "events": [
            {"state": "planning", "timestamp": "2026-12-01T00:00:00Z"},
            {"state": "awaiting_plan_approval", "timestamp": "2026-12-01T00:01:00Z"},
            {"state": "implementing", "timestamp": "2026-12-01T00:02:00Z"},
            {"state": "verifying", "timestamp": "2026-12-01T00:05:00Z"},
            {"state": "pr_opened", "timestamp": "2026-12-01T00:06:00Z"},
        ],
        "pr": {"number": 9, "url": "https://github.com/a/b/pull/9"},
        "pr_lifecycle": {"merged_at": "2026-12-01T00:16:00Z"},
        "model_usage": [
            {
                "role": "implementer",
                "provider": "anthropic",
                "model": "claude-sonnet-4-6",
                "usage": {"input_tokens": 1000, "output_tokens": 500, "total_tokens": 1500},
            }
        ],
    }
    in_progress_run = {
        "id": "r-active",
        "backlog_item_id": "item-b",
        "mode": "live",
        "state": "implementing",
        "title": "Active ticket",
        "events": [{"state": "planning", "timestamp": "2026-12-02T01:00:00Z"}],
        "model_usage": [
            {
                "role": "planner",
                "provider": "gemini",
                "model": "gemini-2.5-flash",
                "usage": {"total_tokens": 2000},
            }
        ],
    }
    stop_cases = [
        ("s-cancel", "cancelled", "Cancelled by user", [], []),
        ("s-closed", "pr_closed_unmerged", "Closed PR", [], []),
        (
            "s-sec",
            "needs_attention",
            "Security blocked",
            [{"kind": "security_review", "status": "failed"}],
            [],
        ),
        ("s-rev", "needs_attention", "Independent review blocked", [], []),
        ("s-test", "needs_attention", "Tests failed", [{"kind": "unit_tests", "status": "failed"}], []),
        ("s-lint", "needs_attention", "Ruff failed", [], [{"code": "B006"}]),
        ("s-503", "needs_attention", "Model request failed (HTTP 503)", [], []),
        ("s-schema", "needs_attention", "Response schema rejected", [], []),
        ("s-size", "needs_attention", "Candidate exceeds workspace size limit", [], []),
        ("s-other", "needs_attention", "Unexpected blocker", [], []),
    ]
    failed_runs = [
        {
            "id": rid,
            "backlog_item_id": "item-a" if rid == "s-other" else None,
            "mode": "live",
            "state": state,
            "title": "Add search" if rid == "s-other" else f"Fail {rid}",
            "events": [{"state": "planning", "message": msg, "timestamp": "2026-11-30T00:00:00Z"}],
            "evidence": ev,
            "verification_failures": vf,
            "model_usage": [
                {
                    "role": "planner",
                    "provider": "openai",
                    "model": "gpt-4.1",
                    "usage": {"input_tokens": 400, "output_tokens": 100, "total_tokens": 500},
                }
            ],
        }
        for rid, state, msg, ev, vf in stop_cases
    ]
    out = analytics.summarize([*failed_runs, merged_run, in_progress_run], [], mode="live", now=NOW)
    assert out["summary"]["prs_merged"] == 1
    assert out["summary"]["attempts_per_merged_pr"] == 12.0
    stages = {s["key"]: s for s in out["stage_durations"]}
    assert stages["agent_build"]["median_seconds"] == 240.0
    assert stages["human_pr_wait"]["p90_seconds"] == 600.0
    codes = {f["code"] for f in out["failure_taxonomy"]}
    assert codes == {
        "cancelled_or_expired",
        "pr_closed_unmerged",
        "security_review_block",
        "code_review_block",
        "sandbox_test_failure",
        "lint_failure",
        "provider_transport_error",
        "model_schema_or_policy",
        "policy_or_resource_gate",
        "other_failure",
    }
    econ = out["token_economics"]
    assert econ["productive_tokens"] == 1500
    assert econ["in_progress_tokens"] == 2000
    assert econ["failed_or_abandoned_tokens"] == 5000
    assert econ["estimated_total_cost_usd"] is None
    assert econ["priced_subtotal_usd"] > 0 and econ["estimated_cost_per_merged_pr_usd"] is None
    assert len(out["model_scorecard"]) == 3
    assert [d["date"] for d in out["daily_trends"]] == ["2026-11-30", "2026-12-01", "2026-12-02"]
    top_ledger = next(row for row in out["delivery_ledger"] if row["latest_run_id"] == "r-merged")
    assert top_ledger["attempts"] == 2 and top_ledger["merged"] is True and top_ledger["pr_number"] == 9


def test_recent_activity_includes_older_runs_and_thresholds():
    r = sample()
    r.update(
        state="needs_attention",
        events=[
            {"timestamp": (NOW - timedelta(minutes=20)).isoformat(), "state": "repairing"},
            {"timestamp": (NOW - timedelta(minutes=2)).isoformat(), "state": "repairing"},
            {
                "timestamp": NOW.isoformat(),
                "state": "needs_attention",
                "message": "Review blocked publication",
            },
        ],
        model_usage=[
            {
                "provider": "openai",
                "model": "gpt-6.2-sol",
                "usage": {"input_tokens": 0, "total_tokens": 1000000, "output_tokens": 1000000},
            }
        ],
    )
    stalled = {**r, "id": "idle", "state": "verifying", "events": [r["events"][0]]}
    report = analytics.summarize([r, stalled], [], now=NOW, window="5m")
    activity = report["activity"]
    assert report["summary"]["runs_started"] == 0
    assert {a["category"] for a in activity["alerts"]} == {
        "repair",
        "blocked",
        "retry limit",
        "delay",
        "budget",
    }
    assert activity["event_count"] == 2
    assert len(activity["bins"]) == 5
    assert sum(b["blocked"] for b in activity["bins"]) == 1
    assert sum(b["repair"] for b in activity["bins"]) == 1


def test_repair_estimate_requires_coverage_and_includes_unsuccessful_runs():
    r = sample()
    r.update(
        spent=1,
        reserved=0,
        model_usage=[
            {
                "provider": "openai",
                "model": "gpt-6.2-sol",
                "usage": {"output_tokens": 0, "total_tokens": 1000000, "input_tokens": 1000000},
            }
        ],
    )
    for event, state in zip(
        r["events"], ["implementing", "repairing", "verifying", "publishing", "pr_opened"], strict=True
    ):
        event["state"] = state
    failed = {**r, "id": "failed", "state": "needs_attention", "events": r["events"][:3]}
    result = analytics.summarize([r, failed], [], now=NOW)["repair_outcomes"]
    assert result["estimated_usd_per_fix"] == 8
    assert result["median_seconds"] == 180
    assert result["by_attempts"] == [{"attempts": 1, "runs": 2, "passed": 1, "stopped": 1}]
    failed["spent"] = 2
    assert analytics.summarize([r, failed], [], now=NOW)["repair_outcomes"]["estimated_usd_per_fix"] is None


def test_model_comparison_requires_matching_role_ticket_revision_and_base():
    first = {**sample(), "backlog_item_id": "ticket", "approved_revision": 1, "base": "commit"}
    second = deepcopy(first)
    second.update(id="second")
    second["model_usage"][0]["model"] = "another"
    different = {**second, "base": "new"}
    assert not analytics.summarize([first, different], [], now=NOW)["matched_tasks"]
    result = analytics.summarize([first, second], [], now=NOW)
    assert {row["model"] for row in result["matched_tasks"]} == {"test", "another"}
    assert result["activity"]["limits"]["repairs"] == 2


def test_reference_prices_match_model_version_cache_and_reported_split():
    from sdlc_platform.analytics_pricing import estimate_call

    usage = {
        "total_tokens": 1000,
        "input_tokens": 900,
        "output_tokens": 100,
        "provider_usage": {"prompt_tokens_details": {"cached_tokens": 800}},
    }
    record = {"model": "gpt-5.4-2026-03-05", "provider": "openai", "usage": usage}
    assert estimate_call(record) == pytest.approx((100 * 2.5 + 800 * 0.25 + 100 * 15) / 1e6)
    assert estimate_call({**record, "model": "gpt-5.4-pro"}) is None
    assert estimate_call({**record, "provider": "openai_compatible"}) is None
    assert estimate_call({**record, "usage": {"total_tokens": 1000}}) is None
    assert estimate_call({**record, "usage": {**usage, "total_tokens": 999}}) is None
    assert estimate_call(
        {"model": "claude-opus-4-6", "provider": "anthropic", "usage": {**usage, "provider_usage": {}}}
    ) == pytest.approx(0.007)
    assert estimate_call(
        {
            "model": "gemini-3.5-flash-lite",
            "provider": "gemini",
            "usage": {
                "input_tokens": 100,
                "output_tokens": 60,
                "total_tokens": 200,
                "provider_usage": {"thoughtsTokenCount": 40},
            },
        }
    ) == pytest.approx(0.00028)


def test_review_repair_counts_and_recent_pr_blocker():
    run = sample()
    run["events"][1]["state"] = "repairing"
    run["pr_lifecycle"] = {
        "state": "pr_open_clean",
        "blocker_history": [{"state": "pr_conflicted", "at": NOW.isoformat()}],
    }
    short = analytics.summarize([run], [], window="5m", now=NOW)
    assert [a["category"] for a in short["activity"]["alerts"]] == ["blocked"]
    report = analytics.summarize([run], [], now=NOW)
    assert report["quality"]["first_pass"] == 0
    assert (
        report["delivery_ledger"][0]["history"][0]["repairs"] == report["delivery_ledger"][0]["repairs"] == 1
    )


@pytest.mark.parametrize("invalid", ["skipped", "duplicate", "old-candidate"])
def test_verified_pr_funnel_matches_publication_gate(invalid):
    from sdlc_platform.live.policy import verify_evidence, with_pr_verification

    run = sample()
    evidence = run["evidence"]
    evidence.extend(
        {"kind": kind, "candidate": "sha", "status": "passed"}
        for kind in ("lint", "security_review", "code_review")
    )
    assert verify_evidence(evidence, "sha")
    assert analytics.summarize([run], [], now=NOW)["summary"]["prs_opened"] == 1
    assert with_pr_verification(run)["local_verification"]["tests"] == 6
    if invalid == "skipped":
        evidence[0]["skipped"] = 1
    elif invalid == "duplicate":
        evidence.append(evidence[0].copy())
    else:
        evidence[0]["candidate"] = "old"
    assert not with_pr_verification(run)["local_verification"]["verified"]
    assert with_pr_verification(run)["local_verification"]["passed_checks"] == 4
    assert analytics.summarize([run], [], now=NOW)["summary"]["prs_opened"] == 0


def test_live_analytics_stage_age_and_pr_blocker_deduplication():
    now = NOW.isoformat()
    started = (NOW - timedelta(minutes=1)).isoformat()
    observed = sample()
    observed.update(
        state="pr_behind_base",
        events=[{"state": "pr_opened", "timestamp": started}],
        pr_lifecycle={"state": "pr_behind_base", "state_since": now, "checked_at": now},
    )
    recorded = {
        **observed,
        "id": "recorded",
        "state": "pr_conflicted",
        "events": [{"state": "pr_conflicted", "timestamp": now}],
        "pr_lifecycle": {"state": "pr_conflicted", "state_since": now, "checked_at": now},
    }
    report = analytics.summarize([observed, recorded], [], now=NOW)
    assert [row["seconds"] for row in report["stage_queue"]] == [0, 0]
    assert report["activity"]["event_count"] == 3
    assert sorted(alert["run_id"] for alert in report["activity"]["alerts"]) == ["r", "recorded"]
    assert analytics.diagnostic_timings([], NOW, NOW) == []


def test_matched_cost_and_ledger_keep_stable_ticket_identity():
    first = {
        **sample(),
        "title": "Same title",
        "backlog_item_id": "ticket",
        "approved_revision": 1,
        "base": "commit",
        "reserved": 0,
    }
    first["model_usage"] = [
        {
            "role": "planner",
            "provider": "openai",
            "model": "gpt-4.1",
            "usage": {"input_tokens": 1000, "output_tokens": 1000, "total_tokens": 2000},
        }
    ]
    second = deepcopy(first)
    second.update(id="retry", pr=None, state="verifying")
    second["events"] = [{"state": "verifying", "timestamp": NOW.isoformat()}]
    second["model_usage"][0]["model"] = "gpt-4.1-mini"
    unlinked = {
        **second,
        "id": "unrelated",
        "backlog_item_id": None,
        "ticket": {"provider": "jira", "external_id": "shared-external-id"},
    }
    external_retry = {**unlinked, "id": "external-retry"}
    manual = {**unlinked, "id": "standalone", "ticket": None}
    report = analytics.summarize([first, second, unlinked, external_retry, manual], [], now=NOW)
    assert {row["model"]: row["cost"] for row in report["matched_tasks"]} == {
        "gpt-4.1": 0.01,
        "gpt-4.1-mini": 0.002,
    }
    ledger = {row["latest_run_id"]: row for row in report["delivery_ledger"]}
    assert ledger["retry"]["attempts"] == 2 and ledger["retry"]["pr_url"] is None
    assert ledger["external-retry"]["attempts"] == 2
    assert ledger["standalone"]["attempts"] == 1


def test_reference_price_declines_invalid_splits_and_handles_large_gemini_context():
    from sdlc_platform.analytics_pricing import estimate_call

    gemini = {
        "provider": "gemini",
        "model": "gemini-2.5-pro",
        "usage": {
            "input_tokens": 200001,
            "output_tokens": 100,
            "total_tokens": 200101,
            "provider_usage": {"thoughtsTokenCount": 0},
        },
    }
    assert estimate_call(gemini) == pytest.approx((200001 * 2.5 + 100 * 15) / 1e6)
    gemini["usage"]["provider_usage"]["thoughtsTokenCount"] = "unknown"
    assert estimate_call(gemini) is None
    gemini["usage"]["provider_usage"] = {"cachedContentTokenCount": -1}
    assert estimate_call(gemini) is None


def test_revision_delivery_origin_and_pilot_shape():
    def attempt(i, origin=None, repo="a", rev=1):
        return {
            "id": str(i),
            "repository": repo,
            "backlog_item_id": str(i),
            "approved_revision": rev,
            "state": "pr_merged" if origin else "needs_attention",
            "pr": {"url": "https://github.com/a/b/pull/1"} if origin else None,
            "events": [{"state": "pr_opened"}] if origin == "Studio" else [],
            "pr_lifecycle": {"manual_pr": True} if origin == "Manual" else {},
        }

    runs = [attempt(i, "Studio" if i < 7 else "Manual" if i < 9 else None) for i in range(16)]
    runs.extend([attempt(i) for i in range(5)] + [{} for _ in range(8)])
    result = analytics.revision_delivery(runs)
    assert len(runs) == 29 and result["missing"] == 8
    assert result["counts"] == {"Studio": 7, "Manual": 2, "No merge": 7}
    assert result == analytics.revision_delivery(runs)
    extra = [attempt(0, "Manual"), attempt(0, "Unknown", repo="b"), attempt(0, rev=2)]
    assert analytics.revision_delivery([runs[0], *extra])["counts"] == {
        "Mixed": 1,
        "Unknown": 1,
        "No merge": 1,
    }


def test_routing_uses_matched_complete_evidence_without_mixing_repositories():
    runs = []
    for ticket in ("a", "b", "c"):
        for model in ("gpt-4.1", "gpt-4.1-mini"):
            r = dict(
                sample(),
                id=ticket + model,
                repository="o/r",
                backlog_item_id=ticket,
                approved_revision=1,
                base="sha",
                spent=1,
                reserved=0,
            )
            r["evidence"].extend(
                {"kind": kind, "status": "passed", "candidate": "sha"}
                for kind in ("lint", "code_review", "security_review")
            )
            r["model_usage"] = [
                {
                    "role": "planner",
                    "provider": "openai",
                    "model": model,
                    "usage": {"input_tokens": 1000, "output_tokens": 1000, "total_tokens": 2000},
                }
            ]
            runs.append(r)

    def suggestions():
        return analytics.summarize(runs, [], now=NOW)["routing_candidates"]

    assert suggestions() == [
        {
            "repository": "o/r",
            "role": "planner",
            "tickets": 3,
            "candidate": "openai/gpt-4.1-mini",
            "alternative": "openai/gpt-4.1",
            "candidate_usd": 0.002,
            "alternative_usd": 0.01,
        }
    ]
    for field, value in (
        ("repository", "other"),
        ("spent", 2),
        ("reserved", 1),
        ("evidence", []),
        ("base", "different"),
        ("state", "cancelled"),
    ):
        old = runs[0][field]
        runs[0][field] = value
        assert not suggestions()
        runs[0][field] = old
    runs[0]["model_usage"][0]["usage"] = {}
    assert not suggestions()

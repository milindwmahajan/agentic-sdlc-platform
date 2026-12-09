from copy import deepcopy
from datetime import UTC, datetime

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
    assert analytics._estimate_cost_usd("unknown-local", 100, 50, 150) is None
    assert analytics._estimate_cost_usd("gpt-5.4", 0, 0, 1000) == 0.0056
    assert analytics._estimate_cost_usd("gpt-5.4", 0, 0, 0) is None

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
    assert econ["estimated_total_cost_usd"] is not None
    assert len(out["model_scorecard"]) == 3
    assert [d["date"] for d in out["daily_trends"]] == ["2026-11-30", "2026-12-01", "2026-12-02"]
    top_ledger = next(row for row in out["delivery_ledger"] if row["latest_run_id"] == "r-merged")
    assert top_ledger["attempts"] == 2 and top_ledger["merged"] is True and top_ledger["pr_number"] == 9

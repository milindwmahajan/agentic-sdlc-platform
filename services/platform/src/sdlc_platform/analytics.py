"""Read-only, snapshot-based delivery analytics. Never calls models or GitHub."""

from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta
from statistics import mean, median
from typing import Literal

from fastapi import APIRouter

from .repositories.context import selected
from .repositories.models import PILOT
from .storage import connection

router = APIRouter(prefix="/v1")


def timestamp(value):
    try:
        parsed = datetime.fromisoformat(value)
        return parsed if parsed.tzinfo else None
    except (ValueError, TypeError, AttributeError):
        return None


def source(scope="active", limit=10000):
    repo = selected() or PILOT
    with connection() as c:
        c.execute("SET LOCAL statement_timeout = '5s'")
        rows = c.execute(
            """SELECT s.payload,p.payload,
            (SELECT run_id FROM pr_recoveries WHERE parent_id=s.id ORDER BY base LIMIT 1)
            FROM run_snapshots s
            LEFT JOIN pr_observations p ON p.run_id=s.id
            WHERE (%s OR COALESCE(s.payload->>'repository',%s)=%s)
            ORDER BY s.updated_at DESC LIMIT %s""",
            (scope == "all", PILOT, repo, limit + 1),
        ).fetchall()
        tickets = c.execute(
            """SELECT payload FROM backlog_items
            WHERE (%s OR payload->>'repository'=%s)
            ORDER BY payload->>'updated_at' DESC LIMIT %s""",
            (scope == "all", repo, limit + 1),
        ).fetchall()
    runs = []
    for payload, observation, recovery in rows[:limit]:
        value = dict(payload)
        if recovery:
            value["recovery_run_id"] = recovery
        if observation:
            value["pr_lifecycle"] = observation
            if not observation.get("error") and value["state"] in {"pr_opened", "merged"}:
                value["state"] = observation["state"]
        runs.append(value)
    return runs, [t[0] for t in tickets[:limit]], len(rows) > limit or len(tickets) > limit


def summarize(runs, tickets, mode="live", window="30d", now=None):
    now = now or datetime.now(UTC)
    since = None if window == "all" else now - timedelta(days=int(window[:-1]))

    def inside(value):
        return value is not None and value <= now and (since is None or value >= since)

    eligible = [r for r in runs if r.get("mode", "simulation") == mode]
    cohort = []
    undated = 0
    for r in eligible:
        start = timestamp((r.get("events") or [{}])[0].get("timestamp"))
        if not start:
            undated += 1
            if since is None:
                cohort.append(r)
        elif inside(start):
            cohort.append(r)
    approved = (
        sum(
            bool(t.get("approved_revision")) and inside(timestamp((t.get("approval") or {}).get("timestamp")))
            for t in tickets
        )
        if mode == "live"
        else 0
    )

    def verified_pr(r):
        evidence = r.get("evidence", [])
        required = {"lint", "unit_tests", "regression_tests", "code_review", "security_review"}
        return (
            bool(r.get("candidate"))
            and required.issubset({e.get("kind") for e in evidence})
            and all(
                e.get("status") == "passed"
                and e.get("candidate") == r["candidate"]
                and not e.get("findings")
                and (
                    not e.get("kind", "").endswith("tests")
                    or (isinstance(e.get("tests"), int) and e["tests"] > 0)
                )
                for e in evidence
            )
        )

    prs = {r["pr"]["url"] for r in cohort if (r.get("pr") or {}).get("url") and verified_pr(r)}
    merged = {
        r["pr"]["url"]
        for r in cohort
        if (r.get("pr") or {}).get("url") and r.get("state") in {"merged", "pr_merged"}
    }
    durations = defaultdict(list)
    open_intervals = 0
    invalid_intervals = 0
    failures = Counter()
    verified = []
    blocked_reviews = 0
    telemetry = defaultdict(lambda: {"calls": 0, "reported_tokens": 0, "unreported_calls": 0})
    calls = unconfirmed = 0
    for r in cohort:
        events = r.get("events", [])
        end_merge = timestamp((r.get("pr_lifecycle") or {}).get("merged_at"))
        totals = Counter()
        for i, e in enumerate(events):
            start = timestamp(e.get("timestamp"))
            end = timestamp(events[i + 1].get("timestamp")) if i + 1 < len(events) else end_merge
            state = e.get("state")
            bucket = (
                "agent_work"
                if state
                in {
                    "planning",
                    "implementing",
                    "testing",
                    "verifying",
                    "repairing",
                    "discussing_plan",
                    "publishing",
                }
                else "human_wait"
                if state
                in {"awaiting_plan_approval", "pr_opened", "pr_open_clean", "pr_behind_base", "pr_conflicted"}
                else None
            )
            if not bucket:
                continue
            if not end:
                open_intervals += 1
                continue
            if not start or end < start or end > now:
                invalid_intervals += 1
                continue
            totals[bucket] += (end - start).total_seconds()
        for key, seconds in totals.items():
            durations[key].append(seconds)
        evidence = r.get("evidence", [])
        tests = [
            e for e in evidence if e.get("kind") in {"unit_tests", "acceptance_tests", "regression_tests"}
        ]
        if {"unit_tests", "regression_tests"}.issubset({e.get("kind") for e in tests}) and all(
            e.get("status") == "passed"
            and isinstance(e.get("tests"), int)
            and e["tests"] > 0
            and e.get("candidate") == r.get("candidate")
            and r.get("candidate")
            and not e.get("findings")
            and all(e.get(key, 0) == 0 for key in ("failures", "errors", "skipped"))
            for e in tests
        ):
            verified.append(r)
        bad = {e.get("kind", "unknown") for e in evidence if e.get("status") in {"failed", "blocked"}}
        bad.update(
            f.get("kind") or ("lint" if f.get("code") else "unknown")
            for f in r.get("verification_failures", [])
        )
        if bad & {"code_review", "security_review"}:
            blocked_reviews += 1
        if r.get("state") in {"pr_conflicted", "pr_behind_base"}:
            bad.add("conflict/stale_base")
        failures.update(bad)
        if mode == "live":
            calls += r.get("spent", 0) + r.get("discussion_spent", 0)
            unconfirmed += r.get("reserved", 0)
            for record in r.get("model_usage", []):
                key = (
                    record.get("role", "unknown"),
                    record.get("provider", "unknown"),
                    record.get("model", "unknown"),
                )
                value = telemetry[key]
                value["calls"] += 1
                tokens = (record.get("usage") or {}).get("total_tokens")
                if isinstance(tokens, int) and not isinstance(tokens, bool) and tokens >= 0:
                    value["reported_tokens"] += tokens
                else:
                    value["unreported_calls"] += 1
    attempts = [
        r
        for r in cohort
        if r in verified
        or (
            any(e.get("state") == "verifying" for e in r.get("events", []))
            and r.get("state") in {"needs_attention", "cancelled", "expired"}
        )
    ]
    first = sum(r.get("cycle", 0) == 0 for r in verified)
    return {
        "mode": mode,
        "window": window,
        "generated_at": now.isoformat(),
        "funnel": [
            {"label": "Approved tickets", "count": approved},
            {"label": "Runs started", "count": len(cohort)},
            {
                "label": "Plans approved",
                "count": sum(bool(r.get("plan_approval") or r.get("approved_plan")) for r in cohort),
            },
            {
                "label": "Verified PRs opened" if mode == "live" else "Simulations verified",
                "count": len(prs) if mode == "live" else len(verified),
            },
            {
                "label": "Confirmed merges" if mode == "live" else "Demos completed",
                "count": len(merged) if mode == "live" else sum(r.get("state") == "reviewed" for r in cohort),
            },
        ],
        "durations": [
            {
                "label": k,
                "mean_seconds": mean(durations[k]) if durations[k] else None,
                "median_seconds": median(durations[k]) if durations[k] else None,
                "samples": len(durations[k]),
            }
            for k in ("agent_work", "human_wait")
        ],
        "open_intervals": open_intervals,
        "invalid_intervals": invalid_intervals,
        "quality": {
            "verification_attempts": len(attempts),
            "verified": len(verified),
            "first_pass": first,
            "first_pass_rate": first / len(attempts) if attempts else None,
            "repair_recoveries": sum(r.get("cycle", 0) > 0 for r in verified),
            "review_blocks": blocked_reviews,
            "failure_reasons": [{"label": k, "count": v} for k, v in failures.most_common()],
        },
        "telemetry": [
            {"role": key[0], "provider": key[1], "model": key[2], **value}
            for key, value in sorted(telemetry.items())
        ],
        "completed_call_accounting": calls,
        "reserved_or_unconfirmed_calls": unconfirmed,
        "undated_runs": undated,
        "notes": [
            "Run cohort is selected by first recorded event; ticket approvals use their own approval dates. Counts have different units and are not conversion percentages.",
            "PRs and merges are deduplicated by URL within the selected cohort. Merge is not deployment.",
            "Durations include closed recorded intervals only, summed per run. Open intervals are excluded; PR wait includes CI and integration delays, not only human effort.",
            "Quality uses retained final evidence and repair counters, not a complete history of every test execution. Incomplete verification is not a pass.",
            "Approval counts cover retained approved ticket revisions. Older overwritten approvals may not be available.",
            "Tokens are provider-reported. Costs are unpriced; missing usage and unconfirmed calls are not zero cost.",
        ],
    }


@router.get("/analytics")
def analytics(
    mode: Literal["live", "simulation"] = "live",
    scope: Literal["active", "all"] = "active",
    window: Literal["7d", "30d", "all"] = "30d",
):
    runs, tickets, truncated = source(scope)
    return {
        **summarize(runs, tickets, mode, window),
        "scope": scope,
        "repository": selected() or PILOT,
        "truncated": truncated,
        "limit": 10000,
    }


@router.get("/board")
def board(scope: Literal["active", "all"] = "active"):
    from .backlog.dependencies import with_delivery
    from .backlog.models import check

    repo = selected() or PILOT
    runs, items, truncated = source(scope, 1000)
    with connection() as c:
        epic_rows = c.execute(
            """SELECT payload FROM epics
            WHERE COALESCE(payload->>'state', '') NOT IN ('materialized', 'archived')
            AND (%s OR COALESCE(payload->>'repository', %s) = %s)
            ORDER BY COALESCE(payload->>'updated_at', '') DESC, id""",
            (scope == "all", PILOT, repo),
        ).fetchall()
    epics = [
        {
            "id": e["id"],
            "title": (e.get("goal") or {}).get("title") or "",
            "state": e.get("state") or "draft",
            "revision": e.get("revision") or 1,
            "repository": e.get("repository") or PILOT,
            "ticket_count": len((e.get("proposal") or {}).get("tickets") or []),
            "question_count": len((e.get("proposal") or {}).get("questions") or []),
        }
        for (e,) in epic_rows
    ]
    return {
        "runs": runs,
        "items": with_delivery([{**i, "readiness": check(i)} for i in items]),
        "epics": epics,
        "truncated": truncated,
        "limit": 1000,
        "repository": repo,
    }

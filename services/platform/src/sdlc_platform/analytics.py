"""Read-only, snapshot-based delivery analytics. Never calls models or GitHub."""

from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta
from statistics import mean, median
from typing import Annotated, Literal

from fastapi import APIRouter, Query

from .analytics_alerts import activity_report
from .analytics_pricing import estimate_call
from .live.policy import verify_evidence, with_pr_verification
from .prs.store import manual_delivery
from .repositories.context import selected
from .repositories.models import PILOT
from .storage import connection

router = APIRouter(prefix="/v1")

_STAGE_DEFINITIONS: tuple[tuple[str, str], ...] = (
    ("agent_build", "Agent: Plan & Build"),
    ("agent_verify", "Agent: Verify & Repair"),
    ("human_plan_wait", "Human: Plan Approval Wait"),
    ("human_pr_wait", "Human: PR Review & Merge Wait"),
)

_EVENT_BUCKETS: dict[str, tuple[str, str]] = {
    "planning": ("agent_work", "agent_build"),
    "implementing": ("agent_work", "agent_build"),
    "testing": ("agent_work", "agent_build"),
    "discussing_plan": ("agent_work", "human_plan_wait"),
    "verifying": ("agent_work", "agent_verify"),
    "repairing": ("agent_work", "agent_verify"),
    "publishing": ("agent_work", "agent_verify"),
    "awaiting_plan_approval": ("human_wait", "human_plan_wait"),
    "awaiting_review_retry": ("human_wait", "human_pr_wait"),
    "pr_opened": ("human_wait", "human_pr_wait"),
    "pr_open_clean": ("human_wait", "human_pr_wait"),
    "pr_behind_base": ("human_wait", "human_pr_wait"),
    "pr_conflicted": ("human_wait", "human_pr_wait"),
    "pr_status_pending": ("human_wait", "human_pr_wait"),
    "awaiting_checks": ("human_wait", "human_pr_wait"),
    "merging": ("human_wait", "human_pr_wait"),
}


def _valid_token_int(value) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0


def _percentile(values: list[float], pct: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    position = (len(ordered) - 1) * pct
    low = int(position)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


STOP_LABELS = {
    "local_model_block": "Blocked before the agent call",
    "missing_runtime_change": "Application change missing",
    "verification_budget": "Insufficient verification budget",
    "base_changed": "Base branch changed",
    "test_author_schema": "Invalid test-agent format",
    "test_author_policy": "Test-agent file policy rejection",
    "repair_rejected": "Repair output rejected",
    "implementation_schema": "Invalid implementation format",
    "implementation_policy": "Implementation policy rejection",
    "missing_unit_tests": "Missing implementation tests",
    "disk_space": "Insufficient disk space",
}


def classify_stop_reason(run: dict) -> tuple[str, str] | None:
    state = run.get("state")
    if state in {"cancelled", "expired"}:
        return ("cancelled_or_expired", "Cancelled / Expired")
    if state == "pr_closed_unmerged":
        return ("pr_closed_unmerged", "PR Closed Unmerged")
    if state != "needs_attention":
        return None
    failed_kinds = {
        e.get("kind") for e in run.get("evidence", []) if e.get("status") in {"failed", "blocked"}
    }
    failures = run.get("verification_failures", [])
    failed_kinds.update(f.get("kind") for f in failures if f.get("kind"))
    msg = ((run.get("events") or [{}])[-1].get("message") or "").lower()
    # Explicit terminal causes outrank evidence left over from a previous check.
    code = run.get("stop_code")
    if code in STOP_LABELS:
        return code, STOP_LABELS[code]
    for prefix, code in (
        ("execution budget cannot cover", "verification_budget"),
        ("execution call limit reached after code-review repair", "verification_budget"),
        ("base changed;", "base_changed"),
        ("test-agent response schema rejected", "test_author_schema"),
        ("test-agent file policy rejected", "test_author_policy"),
        ("repair output violates", "repair_rejected"),
        ("repair rejected:", "repair_rejected"),
        ("acceptance repair", "repair_rejected"),
    ):
        if prefix in msg:
            return code, STOP_LABELS[code]
    if "implementation output violates the schema" in msg:
        if "file policy" in msg:
            return ("model_schema_or_policy", "Model Schema / Policy Rejection")
        return ("implementation_schema", "Invalid implementation format")
    if "implementation must include new unit tests" in msg:
        return ("missing_unit_tests", "Missing implementation tests")
    if "implementation rejected:" in msg:
        return ("implementation_policy", "Implementation policy rejection")
    if "disk space" in msg or "gib free" in msg:
        return ("disk_space", "Insufficient disk space")
    if "security_review" in failed_kinds or "security review" in msg:
        return ("security_review_block", "Security Review Block")
    if "code_review" in failed_kinds or "independent review" in msg:
        return ("code_review_block", "Code Review Block")
    if failed_kinds & {"unit_tests", "regression_tests", "acceptance_tests"} or "test" in msg:
        return ("sandbox_test_failure", "Sandbox Test Failure")
    if "lint" in failed_kinds or any(f.get("code") for f in failures) or "lint" in msg or "ruff" in msg:
        return ("lint_failure", "Lint / Format Failure")
    if any(
        k in msg for k in ("503", "502", "504", "429", "timeout", "transport", "connection", "rate limit")
    ):
        return ("provider_transport_error", "Provider Transport / 5xx")
    if any(k in msg for k in ("schema", "json", "rejected", "protected")):
        return ("model_schema_or_policy", "Model Schema / Policy Rejection")
    if any(k in msg for k in ("size limit", "disk", "baseline", "manifest", "call limit", "budget")):
        return ("policy_or_resource_gate", "Size / Disk / Budget Gate")
    return ("other_failure", "Other Blocker")


def _accumulate_cost(current: float | None, added: float | None) -> float | None:
    if added is None:
        return current
    return (current or 0.0) + added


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
        value = manual_delivery(dict(payload), observation)
        if recovery:
            value["recovery_run_id"] = recovery
        if observation:
            value["pr_lifecycle"] = observation
            if not observation.get("error") and value["state"] in {"pr_opened", "merged"}:
                value["state"] = observation["state"]
        runs.append(value)
    return runs, [t[0] for t in tickets[:limit]], len(rows) > limit or len(tickets) > limit


def revision_delivery(cohort):
    """Count merged revisions by publication evidence within the selected attempt window."""
    groups = defaultdict(list)
    missing = 0
    for r in cohort:
        key = (r.get("repository"), r.get("backlog_item_id"), r.get("approved_revision"))
        if not all(key):
            missing += 1
            continue
        pr = (r.get("pr") or {}).get("url")
        origin = None
        if pr and r.get("state") in {"merged", "pr_merged"}:
            if (r.get("pr_lifecycle") or {}).get("manual_pr"):
                origin = "Manual"
            elif any(e.get("state") == "pr_opened" for e in r.get("events") or []):
                origin = "Studio"
            else:
                origin = "Unknown"
        groups[key].append(
            {"id": r["id"], "state": r.get("automation_state", r["state"]), "pr": pr, "origin": origin}
        )
    rows = []
    counts = Counter()
    for (repo, ticket, revision), attempts in groups.items():
        origins = {a["origin"] for a in attempts if a["origin"]}
        label = "Mixed" if len(origins) > 1 else next(iter(origins), "No merge")
        counts[label] += 1
        rows.append(
            {
                "repository": repo,
                "ticket": ticket,
                "revision": revision,
                "attempts": attempts,
                "origin": label,
            }
        )
    return {"counts": dict(counts), "missing": missing, "rows": rows}


def routing_candidates(matched_tasks):
    """Compare only fully priced, verified runs within the same repository and role."""
    groups = defaultdict(list)
    for task, models in matched_tasks.items():
        if len(models) > 1:
            groups[(task[0], task[4])].append((task[1], models))
    suggestions = []
    for (repository, role), pairs in sorted(groups.items()):
        tickets = len({ticket for ticket, _ in pairs})
        if tickets < 3:
            continue
        models = set(pairs[0][1])
        if any(
            set(rows) != models
            or any(
                not row["eligible"] or row["priced"] != row["calls"] or row["cost"] <= 0
                for row in rows.values()
            )
            for _, rows in pairs
        ):
            continue
        # Equal weight per matched revision/base, including every retry within a run.
        costs = sorted(
            (round(mean(rows[key]["cost"] / len(rows[key]["runs"]) for _, rows in pairs), 6), *key)
            for key in models
        )
        best, alternate = costs[:2]
        if best[0] > 0 and best[0] < alternate[0]:
            suggestions.append(
                {
                    "repository": repository,
                    "role": role,
                    "tickets": tickets,
                    "candidate": "/".join(best[1:]),
                    "alternative": "/".join(alternate[1:]),
                    "candidate_usd": best[0],
                    "alternative_usd": alternate[0],
                }
            )
    return suggestions


def summarize(
    runs, tickets, mode="live", window="30d", now=None, *, budget_usd=1.0, repairs=2, idle_minutes=15
):
    now = now or datetime.now(UTC)
    since = None
    if window != "all":
        amount = int(window[:-1])
        duration = timedelta(minutes=amount) if window.endswith("m") else timedelta(days=amount)
        since = now - duration

    def inside(value):
        return value is not None and value <= now and (since is None or value >= since)

    eligible = [r for r in runs if r.get("mode", "simulation") == mode]
    cohort = []
    run_starts: dict[int, datetime | None] = {}
    undated = 0
    for r in eligible:
        start = timestamp((r.get("events") or [{}])[0].get("timestamp"))
        if not start:
            undated += 1
            if since is None:
                cohort.append(r)
                run_starts[id(r)] = None
        elif inside(start):
            cohort.append(r)
            run_starts[id(r)] = start
    approved = (
        sum(
            bool(t.get("approved_revision")) and inside(timestamp((t.get("approval") or {}).get("timestamp")))
            for t in tickets
        )
        if mode == "live"
        else 0
    )

    def verified_pr(r):
        return verify_evidence(r.get("evidence") or [], r.get("candidate"))

    prs = {r["pr"]["url"] for r in cohort if (r.get("pr") or {}).get("url") and verified_pr(r)}
    merged = {
        r["pr"]["url"]
        for r in cohort
        if (r.get("pr") or {}).get("url") and r.get("state") in {"merged", "pr_merged"}
    }
    durations = defaultdict(list)
    stage_durations_map = defaultdict(list)
    open_intervals = 0
    invalid_intervals = 0
    failures = Counter()
    stop_reasons: dict[tuple[str, str], list[str]] = defaultdict(list)
    verified = []
    verified_ids: set[int] = set()
    blocked_reviews = 0
    telemetry = defaultdict(
        lambda: {
            "calls": 0,
            "reported_tokens": 0,
            "input_tokens": 0,
            "output_tokens": 0,
            "unreported_calls": 0,
            "priced_calls": 0,
            "estimated_cost_usd": None,
        }
    )
    matched_tasks = defaultdict(dict)
    model_cards: dict[tuple[str, str], dict] = {}
    calls = unconfirmed = local_blocks = 0
    total_in = total_out = total_tok = productive_tok = failed_tok = in_progress_tok = 0
    total_cost: float | None = None
    daily: dict[str, dict] = {}
    ledger: dict[tuple, dict] = {}
    stage_queue = []
    priced_total = expected_total = 0
    repair_counts = {}
    repair_seconds = []
    repair_groups = defaultdict(lambda: {"runs": 0, "passed": 0, "stopped": 0})
    repair_cost = 0.0
    repair_pricing_complete = True
    for r in cohort:
        events = r.get("events", [])
        state = r.get("state")
        if events and (state in _EVENT_BUCKETS or state in {"queued", "needs_attention"}):
            latest = events[-1]
            observation = r.get("pr_lifecycle") or {}
            if (
                observation.get("state") == state
                and not observation.get("error")
                and latest.get("state") != state
            ):
                latest = {
                    "state": state,
                    "timestamp": observation.get("state_since") or observation.get("checked_at"),
                    "message": "Latest observed PR status",
                }
            changed = timestamp(latest.get("timestamp"))
            if changed and changed <= now and latest.get("state") == state:
                stage_queue.append(
                    {
                        "id": r["id"],
                        "title": r.get("title") or r["id"],
                        "state": state,
                        "seconds": (now - changed).total_seconds(),
                        "message": latest.get("message") or "",
                    }
                )
        end_merge = timestamp((r.get("pr_lifecycle") or {}).get("merged_at"))
        totals = Counter()
        stage_totals = Counter()
        for i, e in enumerate(events):
            start = timestamp(e.get("timestamp"))
            end = timestamp(events[i + 1].get("timestamp")) if i + 1 < len(events) else end_merge
            buckets = _EVENT_BUCKETS.get(e.get("state"))
            if not buckets:
                continue
            if not end:
                open_intervals += 1
                continue
            if not start or end < start or end > now:
                invalid_intervals += 1
                continue
            delta = (end - start).total_seconds()
            totals[buckets[0]] += delta
            stage_totals[buckets[1]] += delta
        for key, seconds in totals.items():
            durations[key].append(seconds)
        for key, seconds in stage_totals.items():
            stage_durations_map[key].append(seconds)
        evidence = r.get("evidence", [])
        tests = [
            e for e in evidence if e.get("kind") in {"unit_tests", "acceptance_tests", "regression_tests"}
        ]
        is_verified = {"unit_tests", "regression_tests"}.issubset({e.get("kind") for e in tests}) and all(
            e.get("status") == "passed"
            and isinstance(e.get("tests"), int)
            and e["tests"] > 0
            and e.get("candidate") == r.get("candidate")
            and r.get("candidate")
            and not e.get("findings")
            and all(e.get(key, 0) == 0 for key in ("failures", "errors", "skipped"))
            for e in tests
        )
        if is_verified:
            verified.append(r)
            verified_ids.add(id(r))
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
        reason = classify_stop_reason(r)
        if reason:
            stop_reasons[reason].append(r["id"])
        is_merged_run = (
            mode == "live"
            and bool((r.get("pr") or {}).get("url"))
            and r.get("state") in {"merged", "pr_merged"}
        ) or (mode != "live" and r.get("state") == "reviewed")
        is_stopped = r.get("state") in {"needs_attention", "cancelled", "expired", "pr_closed_unmerged"}
        run_tokens = 0
        run_cost: float | None = None
        priced_calls = 0
        if mode == "live":
            calls += r.get("spent", 0) + r.get("discussion_spent", 0)
            unconfirmed += r.get("reserved", 0)
            local_blocks += sum(op.get("outcome") == "blocked_locally" for op in r.get("operations", []))
            for record in r.get("model_usage", []):
                role = record.get("role", "unknown")
                provider = record.get("provider", "unknown")
                model_name = record.get("model", "unknown")
                key = (role, provider, model_name)
                value = telemetry[key]
                value["calls"] += 1
                card = model_cards.setdefault(
                    (provider, model_name),
                    {
                        "calls": 0,
                        "reported_tokens": 0,
                        "estimated_cost_usd": None,
                        "touched": set(),
                        "verified": set(),
                        "merged": set(),
                        "failed": set(),
                    },
                )
                card["calls"] += 1
                card["touched"].add(r["id"])
                if is_verified:
                    card["verified"].add(r["id"])
                if is_merged_run:
                    card["merged"].add(r["id"])
                elif is_stopped:
                    card["failed"].add(r["id"])
                match = None
                if (
                    r.get("backlog_item_id")
                    and r.get("approved_revision")
                    and isinstance(r.get("base"), str)
                    and r["base"]
                ):
                    task = (
                        r.get("repository") or PILOT,
                        r["backlog_item_id"],
                        r["approved_revision"],
                        r["base"],
                        role,
                    )
                    match = matched_tasks[task].setdefault(
                        (provider, model_name),
                        {
                            "runs": set(),
                            "verified": set(),
                            "calls": 0,
                            "priced": 0,
                            "cost": 0.0,
                            "eligible": True,
                            "title": r.get("title") or r["backlog_item_id"],
                        },
                    )
                    match["eligible"] &= bool(
                        verified_pr(r)
                        and not is_stopped
                        and not r.get("reserved")
                        and len(r["model_usage"]) == r.get("spent", 0) + r.get("discussion_spent", 0)
                        and role
                        in {"planner", "implementer", "test_author", "code_review", "security_review"}
                        and all(
                            (entry.get("provider"), entry.get("model")) == (provider, model_name)
                            for entry in r["model_usage"]
                            if entry.get("role") == role
                        )
                    )
                    match["runs"].add(r["id"])
                    match["calls"] += 1
                    if is_verified:
                        match["verified"].add(r["id"])
                usage = record.get("usage") or {}
                tokens = usage.get("total_tokens")
                if isinstance(tokens, int) and not isinstance(tokens, bool) and tokens >= 0:
                    in_tok = _valid_token_int(usage.get("input_tokens"))
                    out_tok = _valid_token_int(usage.get("output_tokens"))
                    value["reported_tokens"] += tokens
                    value["input_tokens"] += in_tok
                    value["output_tokens"] += out_tok
                    total_in += in_tok
                    total_out += out_tok
                    total_tok += tokens
                    run_tokens += tokens
                    if is_merged_run:
                        productive_tok += tokens
                    elif is_stopped:
                        failed_tok += tokens
                    else:
                        in_progress_tok += tokens
                    est = estimate_call(record)
                    if est is not None:
                        if match is not None:
                            match["priced"] += 1
                            match["cost"] += est
                        card["priced"] = card.get("priced", 0) + 1
                        priced_calls += 1
                        value["priced_calls"] += 1
                    value["estimated_cost_usd"] = _accumulate_cost(value["estimated_cost_usd"], est)
                    card["reported_tokens"] += tokens
                    card["estimated_cost_usd"] = _accumulate_cost(card["estimated_cost_usd"], est)
                    total_cost = _accumulate_cost(total_cost, est)
                    run_cost = _accumulate_cost(run_cost, est)
                else:
                    value["unreported_calls"] += 1
        repair_events = [event for event in events if event.get("state") == "repairing"]
        count = max(len(repair_events), r.get("cycle", 0))
        repair_counts[id(r)] = count
        accounted = max(
            len(r.get("model_usage", [])), r.get("spent", 0) + r.get("discussion_spent", 0)
        ) + r.get("reserved", 0)
        if mode == "live":
            expected_total += accounted
            priced_total += priced_calls
        if count and mode == "live":
            depth = count
            group = repair_groups[depth]
            group["runs"] += 1
            start = timestamp(repair_events[0].get("timestamp")) if repair_events else None
            last_repair = timestamp(repair_events[-1].get("timestamp")) if repair_events else None
            published = next(
                (
                    dt
                    for e in events
                    if e.get("state") == "publishing"
                    and (dt := timestamp(e.get("timestamp")))
                    and last_repair
                    and last_repair <= dt <= now
                ),
                None,
            )
            if published and start and start <= published:
                repair_seconds.append((published - start).total_seconds())
                group["passed"] += 1
            elif is_stopped:
                group["stopped"] += 1
            repair_cost += run_cost or 0
            repair_pricing_complete &= bool(accounted and accounted == priced_calls and not r.get("reserved"))
        start_dt = run_starts[id(r)]
        if start_dt:
            day_key = start_dt.astimezone(UTC).strftime("%Y-%m-%d")
            bucket_day = daily.setdefault(
                day_key,
                {
                    "date": day_key,
                    "runs_started": 0,
                    "verified": 0,
                    "prs_merged": 0,
                    "failed": 0,
                    "tokens": 0,
                },
            )
            bucket_day["runs_started"] += 1
            bucket_day["verified"] += 1 if is_verified else 0
            bucket_day["prs_merged"] += 1 if is_merged_run else 0
            bucket_day["failed"] += 1 if is_stopped else 0
            bucket_day["tokens"] += run_tokens
        ticket = r.get("ticket") or {}
        repo = r.get("repository") or PILOT
        if item_id := r.get("backlog_item_id") or ticket.get("backlog_item_id"):
            ledger_key = (repo, "backlog", item_id)
        elif ticket.get("provider") and ticket.get("external_id"):
            ledger_key = (repo, ticket["provider"], ticket["external_id"])
        elif ticket_url := ticket.get("url") or (r.get("pr") or {}).get("url"):
            ledger_key = (repo, "url", ticket_url)
        else:
            ledger_key = (repo, "run", r["id"])
        entry = ledger.get(ledger_key)
        sort_ts = start_dt.timestamp() if start_dt else 0.0
        if entry is None:
            entry = {
                "title": r.get("title") or r["id"],
                "latest_run_id": r["id"],
                "latest_state": r.get("state", "unknown"),
                "attempts": 0,
                "repairs": 0,
                "agent_seconds": 0.0,
                "total_tokens": 0,
                "estimated_cost_usd": None,
                "pr_number": (r.get("pr") or {}).get("number"),
                "pr_url": (r.get("pr") or {}).get("url"),
                "merged": False,
                "_latest_ts": -1.0,
                "history": [],
            }
            ledger[ledger_key] = entry
        entry["history"].append(
            {
                "id": r["id"],
                "started": start_dt.isoformat() if start_dt else None,
                "state": r.get("state", "unknown"),
                "repairs": count,
                "reason": reason[1] if reason else None,
                "models": sorted({u["model"] for u in r.get("model_usage", []) if u.get("model")}),
            }
        )
        entry["cost_complete"] = entry.get("cost_complete", True) and priced_calls == accounted
        entry["attempts"] += 1
        entry["repairs"] += count
        entry["agent_seconds"] = round(entry["agent_seconds"] + totals["agent_work"], 1)
        entry["total_tokens"] += run_tokens
        entry["estimated_cost_usd"] = _accumulate_cost(entry["estimated_cost_usd"], run_cost)
        entry["merged"] = entry["merged"] or is_merged_run
        if sort_ts >= entry["_latest_ts"]:
            entry["_latest_ts"] = sort_ts
            entry["latest_run_id"] = r["id"]
            entry["latest_state"] = r.get("state", "unknown")
            entry["title"] = r.get("title") or r["id"]
            entry["pr_number"] = (r.get("pr") or {}).get("number")
            entry["pr_url"] = (r.get("pr") or {}).get("url")
    attempts = [
        r
        for r in cohort
        if id(r) in verified_ids
        or (
            any(e.get("state") == "verifying" for e in r.get("events", []))
            and r.get("state") in {"needs_attention", "cancelled", "expired"}
        )
    ]
    first = sum(repair_counts[id(r)] == 0 for r in verified)
    repair_recoveries = sum(repair_counts[id(r)] > 0 for r in verified)
    plans_approved = sum(bool(r.get("plan_approval") or r.get("approved_plan")) for r in cohort)
    runs_with_pr = sum(bool((r.get("pr") or {}).get("url") and verified_pr(r)) for r in cohort)
    runs_merged = sum(
        (
            mode == "live"
            and bool((r.get("pr") or {}).get("url"))
            and r.get("state") in {"merged", "pr_merged"}
        )
        or (mode != "live" and r.get("state") == "reviewed")
        for r in cohort
    )
    pr_count = len(merged) if mode == "live" else runs_merged
    return {
        "mode": mode,
        "window": window,
        "activity": activity_report(
            eligible,
            since,
            now,
            {"budget_usd": budget_usd, "repairs": repairs, "idle_minutes": idle_minutes},
            timestamp,
            estimate_call,
        ),
        "generated_at": now.isoformat(),
        "summary": {
            "runs_started": len(cohort),
            "revision_delivery": revision_delivery(cohort) if mode == "live" else None,
            "prs_opened": len(prs) if mode == "live" else len(verified),
            "prs_merged": len(merged) if mode == "live" else runs_merged,
            "merge_rate": (len(merged & prs) / len(prs)) if mode == "live" and prs else None,
            "attempts_per_merged_pr": round(len(cohort) / len(merged), 2)
            if mode == "live" and merged
            else None,
            "verification_pass_rate": len(verified) / len(attempts) if attempts else None,
            "first_pass_rate": first / len(attempts) if attempts else None,
            "repair_recovery_rate": repair_recoveries / len(attempts) if attempts else None,
            "median_agent_seconds": median(durations["agent_work"]) if durations["agent_work"] else None,
        },
        "funnel": [
            {"label": "Approved tickets", "count": approved},
            {"label": "Runs started", "count": len(cohort)},
            {"label": "Plans approved", "count": plans_approved},
            {
                "label": "Verified PRs opened" if mode == "live" else "Simulations verified",
                "count": len(prs) if mode == "live" else len(verified),
            },
            {
                "label": "Confirmed merges" if mode == "live" else "Demos completed",
                "count": len(merged) if mode == "live" else runs_merged,
            },
        ],
        "ticket_flow": (
            [
                {"label": "Approved tickets", "count": approved},
                {"label": "Verified PRs opened", "count": len(prs)},
                {"label": "Confirmed merges", "count": len(merged)},
            ]
            if mode == "live"
            else [
                {"label": "Simulations started", "count": len(cohort)},
                {"label": "Simulations verified", "count": len(verified)},
                {"label": "Demos completed", "count": runs_merged},
            ]
        ),
        "run_funnel": [
            {"label": "Runs started", "count": len(cohort)},
            {"label": "Plans approved", "count": plans_approved},
            {"label": "Sandbox verified", "count": len(verified)},
            {
                "label": "PR opened" if mode == "live" else "Ready for review",
                "count": runs_with_pr
                if mode == "live"
                else sum(
                    r.get("state") in {"ready_for_review", "reviewed"} or id(r) in verified_ids
                    for r in cohort
                ),
            },
            {"label": "Confirmed merges" if mode == "live" else "Demos completed", "count": runs_merged},
        ],
        "stage_queue": sorted(stage_queue, key=lambda row: -row["seconds"])[:25],
        "durations": [
            {
                "label": k,
                "mean_seconds": mean(durations[k]) if durations[k] else None,
                "median_seconds": median(durations[k]) if durations[k] else None,
                "samples": len(durations[k]),
            }
            for k in ("agent_work", "human_wait")
        ],
        "stage_durations": [
            {
                "key": key,
                "label": label,
                "mean_seconds": mean(stage_durations_map[key]) if stage_durations_map[key] else None,
                "median_seconds": median(stage_durations_map[key]) if stage_durations_map[key] else None,
                "p90_seconds": _percentile(stage_durations_map[key], 0.9),
                "samples": len(stage_durations_map[key]),
            }
            for key, label in _STAGE_DEFINITIONS
        ],
        "open_intervals": open_intervals,
        "invalid_intervals": invalid_intervals,
        "quality": {
            "verification_attempts": len(attempts),
            "verified": len(verified),
            "first_pass": first,
            "first_pass_rate": first / len(attempts) if attempts else None,
            "repair_recoveries": repair_recoveries,
            "review_blocks": blocked_reviews,
            "failure_reasons": [{"label": k, "count": v} for k, v in failures.most_common()],
        },
        "repair_outcomes": {
            "by_attempts": [{"attempts": depth, **group} for depth, group in sorted(repair_groups.items())],
            "verified": len(repair_seconds),
            "median_seconds": median(repair_seconds) if repair_seconds else None,
            "p90_seconds": _percentile(repair_seconds, 0.9),
            "estimated_usd_per_fix": round(repair_cost / len(repair_seconds), 4)
            if repair_seconds and repair_pricing_complete
            else None,
        },
        "failure_taxonomy": [
            {"code": code, "label": label, "count": len(run_ids), "run_ids": run_ids}
            for (code, label), run_ids in sorted(
                stop_reasons.items(), key=lambda pair: (-len(pair[1]), pair[0][0])
            )
        ],
        "telemetry": [
            {
                "role": key[0],
                "provider": key[1],
                "model": key[2],
                **value,
                "avg_tokens_per_call": round(
                    value["reported_tokens"] / (value["calls"] - value["unreported_calls"])
                )
                if value["calls"] > value["unreported_calls"]
                else 0,
            }
            for key, value in sorted(telemetry.items())
        ],
        "token_economics": {
            "total_tokens": total_tok,
            "input_tokens": total_in,
            "output_tokens": total_out,
            "productive_tokens": productive_tok,
            "failed_or_abandoned_tokens": failed_tok,
            "in_progress_tokens": in_progress_tok,
            "productive_share": (productive_tok / total_tok) if total_tok else None,
            "tokens_per_merged_pr": round(total_tok / pr_count) if pr_count and total_tok else None,
            "priced_calls": priced_total,
            "expected_calls": expected_total,
            "priced_subtotal_usd": total_cost,
            "estimated_total_cost_usd": total_cost if priced_total == expected_total else None,
            "estimated_cost_per_merged_pr_usd": round(total_cost / pr_count, 4)
            if total_cost is not None and priced_total == expected_total and pr_count
            else None,
        },
        "routing_candidates": routing_candidates(matched_tasks),
        "matched_tasks": [
            {
                "repository": task[0],
                "ticket": task[1],
                "revision": task[2],
                "base": task[3],
                "role": task[4],
                "title": row["title"],
                "provider": provider,
                "model": model,
                "runs": len(row["runs"]),
                "verified": len(row["verified"]),
                "calls": row["calls"],
                "cost": round(row["cost"], 4) if row["priced"] == row["calls"] else None,
            }
            for task, models in matched_tasks.items()
            if len(models) > 1
            for (provider, model), row in sorted(models.items())
        ],
        "model_scorecard": [
            {
                "provider": provider,
                "model": model_name,
                "calls": card["calls"],
                "reported_tokens": card["reported_tokens"],
                "avg_tokens_per_call": round(card["reported_tokens"] / card["calls"]) if card["calls"] else 0,
                "estimated_cost_usd": card["estimated_cost_usd"]
                if card["calls"] == card.get("priced", 0)
                else None,
                "runs_touched": len(card["touched"]),
                "runs_verified": len(card["verified"]),
                "runs_merged": len(card["merged"]),
                "runs_failed": len(card["failed"]),
                "pass_rate": len(card["verified"]) / len(card["touched"]) if card["touched"] else None,
            }
            for (provider, model_name), card in sorted(
                model_cards.items(), key=lambda item: (-item[1]["calls"], item[0][0], item[0][1])
            )
        ],
        "daily_trends": [
            {
                **row,
                "pass_rate": (row["verified"] / row["runs_started"]) if row["runs_started"] else None,
            }
            for row in (daily[k] for k in sorted(daily))
        ],
        "delivery_ledger": [
            {
                **{k: v for k, v in item.items() if k != "_latest_ts"},
                "estimated_cost_usd": item["estimated_cost_usd"] if item["cost_complete"] else None,
                "history": sorted(
                    item["history"],
                    key=lambda h: timestamp(h["started"]) or datetime.min.replace(tzinfo=UTC),
                    reverse=True,
                )[:25],
            }
            for item in sorted(ledger.values(), key=lambda item: -item["_latest_ts"])[:25]
        ],
        "completed_call_accounting": calls,
        "reserved_or_unconfirmed_calls": unconfirmed,
        "locally_blocked_calls": local_blocks,
        "undated_runs": undated,
        "notes": [
            "Run cohort is selected by first recorded event; ticket approvals use their own approval dates. Counts have different units and are not conversion percentages.",
            "PRs and merges are deduplicated by URL within the selected cohort. Merge is not deployment.",
            "Durations include closed recorded intervals only, summed per run. Open intervals are excluded; PR wait includes CI and integration delays, not only human effort.",
            "Quality uses retained final evidence and repair counters, not a complete history of every test execution. Incomplete verification is not a pass.",
            "Approval counts cover retained approved ticket revisions. Older overwritten approvals may not be available.",
            "Tokens are provider-reported. Reference USD cost estimates are indicative only — verify against provider billing; missing usage and unconfirmed calls are not zero cost.",
        ],
    }


def diagnostic_timings(run_ids, start, end):
    """Count individual recorded operations. Parallel operations can overlap."""
    if not run_ids:
        return []
    with connection() as conn:
        conn.execute("SET LOCAL statement_timeout = '5s'")
        rows = conn.execute(
            """WITH spans AS (
                SELECT created_at, payload, payload->>'event' AS event,
                       max(payload->>'model') FILTER (WHERE payload->>'event'='model_started')
                           OVER (PARTITION BY run_id, diagnostic_id) AS model
                FROM diagnostic_events WHERE run_id = ANY(%s)
                  AND payload->>'event' IN ('model_started','model_completed','model_failed','sandbox_completed')
            ), samples AS (
                SELECT CASE WHEN event='sandbox_completed' THEN 'Sandbox' ELSE 'Model' END AS kind,
                       coalesce(payload->>'role', payload->>'stage', 'unknown') AS role,
                       coalesce(model, 'unknown') AS model,
                       (payload->>'duration_ms')::double precision / 1000 AS seconds,
                       event='model_failed' OR (event='sandbox_completed' AND payload->>'exit_code' != '0') AS failed
                FROM spans WHERE event != 'model_started' AND created_at BETWEEN %s AND %s
                  AND jsonb_typeof(payload->'duration_ms')='number'
            ) SELECT kind, role, CASE WHEN kind='Sandbox' THEN '' ELSE model END AS model_name,
                     count(*), count(*) FILTER (WHERE failed),
                     percentile_cont(0.5) WITHIN GROUP (ORDER BY seconds),
                     percentile_cont(0.9) WITHIN GROUP (ORDER BY seconds)
              FROM samples GROUP BY 1,2,3 ORDER BY 1,2,3""",
            (run_ids, start, end),
        ).fetchall()
    return [
        {
            "kind": k,
            "role": r,
            "model": m,
            "samples": n,
            "failures": f,
            "median_seconds": p50,
            "p90_seconds": p90,
        }
        for k, r, m, n, f, p50, p90 in rows
    ]


@router.get("/analytics")
def analytics(
    mode: Literal["live", "simulation"] = "live",
    scope: Literal["active", "all"] = "active",
    window: Literal["5m", "10m", "15m", "30m", "60m", "7d", "30d", "all"] = "30d",
    budget_usd: Annotated[float, Query(gt=0, le=1000000)] = 1.0,
    repairs: Annotated[int, Query(ge=1, le=1000)] = 2,
    idle_minutes: Annotated[int, Query(ge=1, le=525600)] = 15,
):
    runs, tickets, truncated = source(scope)
    report = summarize(
        runs, tickets, mode, window, budget_usd=budget_usd, repairs=repairs, idle_minutes=idle_minutes
    )
    end = timestamp(report["generated_at"])
    start = end - timedelta(days=7)
    if window != "all":
        start = max(start, timestamp(report["activity"]["bins"][0]["start"]))
    return {
        **report,
        "routing_candidates": [] if truncated else report["routing_candidates"],
        "diagnostic_timings": diagnostic_timings(
            [r["id"] for r in runs if r.get("mode") == "live"], start, end
        )
        if mode == "live"
        else [],
        "scope": scope,
        "repository": selected() or PILOT,
        "truncated": truncated,
        "limit": 10000,
    }


@router.get("/board")
def board(scope: Literal["active", "all"] = "active"):
    from .backlog.dependencies import with_delivery
    from .backlog.models import check
    from .repositories.context import plan_approval_mode
    from .repositories.store import listing

    repo = selected() or PILOT
    mode = plan_approval_mode()
    modes = (
        {item["slug"]: item.get("plan_approval_mode", "manual") for item in listing()}
        if scope == "all"
        else {}
    )
    modes[repo] = mode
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
        "runs": [with_pr_verification(run) for run in runs],
        "items": with_delivery(
            [
                {**i, "readiness": check(i), "plan_approval_mode": modes.get(i.get("repository") or PILOT)}
                for i in items
            ]
        ),
        "epics": epics,
        "plan_approval_mode": mode,
        "truncated": truncated,
        "limit": 1000,
        "repository": repo,
    }

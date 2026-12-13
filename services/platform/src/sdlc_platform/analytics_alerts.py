"""Event-time activity and advisory alerts over retained run snapshots."""

from collections import Counter
from datetime import UTC, timedelta
from math import ceil

PR_BLOCKERS = frozenset({"pr_conflicted", "pr_closed_unmerged", "pr_behind_base"})
BLOCKED = PR_BLOCKERS | {"needs_attention", "merge_unconfirmed", "expired"}
WORKING = {"planning", "implementing", "testing", "verifying", "repairing", "publishing", "merging"}


def activity_report(runs, since, now, limits, timestamp, estimate):
    activity = []
    alerts = []

    def alert(run, when, category, message):
        alerts.append(
            {
                "run_id": run["id"],
                "title": run.get("title") or run["id"],
                "at": when.astimezone(UTC).isoformat(),
                "category": category,
                "message": message,
            }
        )

    for run in runs:
        repairs = 0
        latest = None
        recorded_blockers = set()
        for event in run.get("events", []):
            when = timestamp(event.get("timestamp"))
            if when is None or when > now:
                continue
            state = event.get("state")
            latest = max(latest, when) if latest else when
            if state == "repairing":
                repairs += 1
            if since and when < since:
                continue
            kind = "blocked" if state in BLOCKED else "repair" if state == "repairing" else "other"
            activity.append((when, kind))
            if kind == "blocked":
                recorded_blockers.add((state, when))
            if kind != "other":
                alert(run, when, kind, event.get("message") or str(state))
            if state == "repairing" and repairs == limits["repairs"]:
                alert(run, when, "retry limit", f"Entered repair attempt {repairs}.")
        observation = run.get("pr_lifecycle") or {}
        history = observation.get("blocker_history") or []
        if not history and not observation.get("error") and observation.get("state") in PR_BLOCKERS:
            history = [
                {
                    "state": observation["state"],
                    "at": observation.get("state_since") or observation.get("checked_at"),
                }
            ]
        for transition in history:
            observed_at = timestamp(transition.get("at"))
            observed_state = transition.get("state")
            if (
                observed_state in PR_BLOCKERS
                and observed_at
                and observed_at <= now
                and (since is None or observed_at >= since)
            ):
                if (observed_state, observed_at) in recorded_blockers:
                    continue
                activity.append((observed_at, "blocked"))
                alert(
                    run,
                    observed_at,
                    "blocked",
                    "PR observed " + observed_state.removeprefix("pr_").replace("_", " ") + ".",
                )
        if latest is None:
            continue
        if run.get("state") in WORKING and (now - latest) >= timedelta(minutes=limits["idle_minutes"]):
            alert(
                run,
                now,
                "delay",
                f"No recorded progress for {int((now - latest).total_seconds() // 60)} minutes while {run['state']}.",
            )
        if (since is None or latest >= since) and run.get("mode") == "live":
            known = []
            for call in run.get("model_usage", []):
                cost = estimate(call)
                if cost is not None:
                    known.append(cost)
            if known and sum(known) >= limits["budget_usd"]:
                alert(
                    run, latest, "budget", f"Priced usage totals an estimated ${sum(known):.2f} for this run."
                )

    start = since or min((when for when, _ in activity), default=now)
    span = max(1, (now - start).total_seconds())
    width = 60 if span <= 3600 else 86400 * max(1, ceil(span / (86400 * 60)))
    count = max(1, ceil(span / width))
    bins = [Counter() for _ in range(count)]
    for when, kind in activity:
        index = min(count - 1, int((when - start).total_seconds() // width))
        bins[index][kind] += 1
    alerts.sort(key=lambda a: a["at"], reverse=True)
    return {
        "limits": limits,
        "count": len(alerts),
        "alerts": alerts[:100],
        "bucket_seconds": width,
        "event_count": len(activity),
        "bins": [
            {
                "start": (start + timedelta(seconds=i * width)).isoformat(),
                "end": min(now, start + timedelta(seconds=(i + 1) * width)).isoformat(),
                **{kind: bucket[kind] for kind in ("blocked", "repair", "other")},
            }
            for i, bucket in enumerate(bins)
        ],
    }

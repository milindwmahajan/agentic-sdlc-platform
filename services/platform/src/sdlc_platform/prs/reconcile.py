"""Explicit, read-only GitHub verification for a manually finished backlog ticket."""

import re

from psycopg.types.json import Jsonb

from ..backlog.store import Conflict, approved, locked
from ..governance import record
from ..live.policy import GateError, profile
from ..live.providers import GitHub
from ..storage import connection, get_snapshot
from .service import inspect


def reconcile(run_id, number, expected_head, expected_revision):
    run = get_snapshot(run_id)
    repo = profile()["repository"]
    if (
        not run
        or run.get("mode") != "live"
        or run.get("repository") != repo
        or run.get("state") not in {"needs_attention", "expired", "cancelled"}
        or run.get("revision") != expected_revision
        or run.get("pr")
        or not run.get("backlog_item_id")
        or not run.get("approved_revision")
        or not run.get("approved_plan")
        or run["approved_plan"] != run.get("plan_digest")
        or run.get("candidate") not in (None, expected_head)
    ):
        raise GateError("Select the stopped live run for the approved ticket and verify its commit.")
    ticket = run["backlog_item_id"]
    marker = "BL-" + ticket[:8]
    with GitHub() as gh:
        pr, observation = inspect(gh, {**run, "pr": {"number": number}})
        merge = observation["merge_commit_sha"]
        if (
            observation["state"] != "pr_merged"
            or not observation["merged_at"]
            or not re.fullmatch("[0-9a-f]{40}", merge or "")
            or observation["head"] != expected_head
            or pr["number"] != number
            or pr["base"]["repo"]["full_name"].lower() != repo.lower()
            or set(re.findall(r"\bbl-[a-f0-9]{8}\b", (pr.get("body") or "").lower())) != {marker.lower()}
        ):
            raise GateError(f"Expected a merged PR at the supplied head referencing only {marker}.")
        if merge != observation["base"]:
            comparison = gh.call("GET", f"compare/{merge}...{observation['base']}?per_page=1")
            if comparison.get("status") not in {"ahead", "identical"}:
                raise GateError("Merge commit is absent from the current target branch.")
    link = {"number": number, "url": f"https://github.com/{repo}/pull/{number}", "candidate": expected_head}
    observation.update(
        manual_pr=link, repository=repo, ticket=ticket, approved_revision=run["approved_revision"]
    )
    with connection() as c:
        locked(c)
        c.execute("SELECT pg_advisory_xact_lock(7392407)")
        rows = c.execute(
            """SELECT payload FROM backlog_items WHERE payload->>'repository'=%s
                         AND left(id,8)=%s""",
            (repo, ticket[:8]),
        ).fetchall()
        current = c.execute("SELECT payload FROM run_snapshots WHERE id=%s FOR UPDATE", (run_id,)).fetchone()
        if (
            len(rows) != 1
            or rows[0][0]["id"] != ticket
            or not current
            or current[0] != run
            or rows[0][0].get("run_id") not in (None, run_id)
        ):
            raise GateError("Ambiguous ticket or changed run. Refresh before linking.")
        try:
            approved(rows[0][0], run["approved_revision"])
        except Conflict as exc:
            raise GateError(str(exc)) from exc
        previous = c.execute("SELECT payload FROM pr_observations WHERE run_id=%s", (run_id,)).fetchone()
        if previous and previous[0].get("manual_pr") == link:
            return previous[0]
        if (
            previous
            or c.execute(
                """SELECT 1 FROM pr_recoveries WHERE parent_id=%s
            UNION ALL SELECT 1 FROM run_snapshots s LEFT JOIN pr_observations p ON p.run_id=s.id
            WHERE s.payload->>'repository'=%s AND s.payload->>'mode'='live' AND
            (s.payload->'pr'->>'number'=%s OR p.payload->'manual_pr'->>'number'=%s)""",
                (run_id, repo, str(number), str(number)),
            ).fetchone()
        ):
            raise GateError("A recovery or PR link already exists. Review it before proceeding.")
        c.execute("INSERT INTO pr_observations(run_id,payload) VALUES (%s,%s)", (run_id, Jsonb(observation)))
        record(c, "run:" + run_id, "reconcile_merged_pr", observation)
    return observation

from datetime import datetime

from psycopg.types.json import Jsonb

from ..domain import new_state
from ..storage import connection


def migrate(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS pr_observations (
        run_id text PRIMARY KEY, payload jsonb NOT NULL, updated_at timestamptz NOT NULL DEFAULT now())""")
    conn.execute("""CREATE TABLE IF NOT EXISTS pr_recoveries (
        parent_id text NOT NULL, head text NOT NULL, base text NOT NULL,
        run_id text UNIQUE NOT NULL, request jsonb NOT NULL, started boolean NOT NULL DEFAULT false,
        PRIMARY KEY(parent_id,head,base))""")
    conn.execute("INSERT INTO schema_versions VALUES (8) ON CONFLICT DO NOTHING")


def _checked_at(value):
    try:
        timestamp = datetime.fromisoformat(value.get("checked_at", ""))
    except (TypeError, ValueError):
        return None
    return timestamp if timestamp.tzinfo else None


def observe(run_id, value):
    with connection() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 1))", (run_id,))
        row = conn.execute("SELECT payload FROM pr_observations WHERE run_id=%s", (run_id,)).fetchone()
        previous = row[0] if row else {}
        check_time, previous_check_time = _checked_at(value), _checked_at(previous)
        if check_time and previous_check_time and check_time < previous_check_time:
            return previous
        history = list(previous.get("blocker_history", []))
        prior_state = previous.get("last_observed_state") or previous.get("state")
        previous_start = previous.get("state_since") or previous.get("checked_at")
        blocked = {"pr_conflicted", "pr_closed_unmerged", "pr_behind_base"}
        if not history and prior_state in blocked and previous_start:
            history.append({"state": prior_state, "at": previous_start})
        value = dict(value)
        state = value.get("state")
        if state and value.get("checked_at") and not value.get("error"):
            started = previous_start if prior_state == state and previous_start else value["checked_at"]
            value.update(state_since=started, last_observed_state=state)
            if state in blocked and prior_state != state:
                history.append({"state": state, "at": started})
        elif prior_state and previous_start:
            value.update(state_since=previous_start, last_observed_state=prior_state)
        if history:
            value["blocker_history"] = history
        conn.execute(
            """INSERT INTO pr_observations VALUES (%s,%s,now()) ON CONFLICT(run_id)
            DO UPDATE SET payload=excluded.payload,updated_at=now()""",
            (run_id, Jsonb(value)),
        )
    return value


def manual_delivery(state, observation):
    if (
        observation
        and observation.get("manual_pr")
        and observation.get("state") == "pr_merged"
        and not observation.get("error")
        and observation["repository"] == state.get("repository")
        and observation["ticket"] == state.get("backlog_item_id")
        and observation["approved_revision"] == state.get("approved_revision")
    ):
        return {
            **state,
            "automation_state": state["state"],
            "state": "pr_merged",
            "pr": observation["manual_pr"],
            "pr_lifecycle": observation,
        }
    return state


def overlay(state):
    if not state or (not state.get("pr") and state.get("mode") != "live"):
        return state
    with connection() as conn:
        recovery = conn.execute(
            "SELECT run_id FROM pr_recoveries WHERE parent_id=%s ORDER BY base LIMIT 1", (state["id"],)
        ).fetchone()
        row = conn.execute("SELECT payload FROM pr_observations WHERE run_id=%s", (state["id"],)).fetchone()
    result = manual_delivery(dict(state), row[0] if row else None)
    if row:
        result["pr_lifecycle"] = row[0]
        if not row[0].get("error") and state["state"] in ("pr_opened", "merged"):
            result["state"] = row[0]["state"]
    if recovery:
        result["recovery_run_id"] = recovery[0]
    from ..live.policy import with_pr_verification

    return with_pr_verification(result)


def enqueue(parent, observation, request, run_id, *, backlog_item_id=None):
    from ..backlog.store import Conflict, locked
    from ..live.policy import GateError
    from ..product_owner import ensure_open

    with connection() as conn:
        locked(conn)
        conn.execute("SELECT pg_advisory_xact_lock(7392407)")
        if conn.execute(
            "SELECT 1 FROM pr_observations WHERE run_id=%s AND payload ? 'manual_pr'", (parent,)
        ).fetchone():
            raise GateError("This ticket already has a verified manual merge. Retry blocked.")
        # One recovery per original run: failures remain visible and cannot silently spend again.
        old = conn.execute("SELECT run_id FROM pr_recoveries WHERE parent_id=%s", (parent,)).fetchone()
        if old:
            return old[0]
        # Recheck under the same lock as epic closure; retry/recovery cannot bypass it.
        ext = request.get("_external_ticket") or {}
        linked = conn.execute(
            """SELECT payload FROM backlog_items WHERE id=%s OR payload->>'run_id'=%s
            OR id=(SELECT payload->>'backlog_item_id' FROM run_snapshots WHERE id=%s)""",
            (backlog_item_id or ext.get("backlog_item_id"), parent, parent),
        ).fetchall()
        try:
            for (item,) in linked:
                ensure_open(conn, item.get("epic_id"))
        except Conflict as exc:
            raise GateError(str(exc)) from None
        conn.execute(
            "INSERT INTO pr_recoveries VALUES (%s,%s,%s,%s,%s,false)",
            (parent, observation["head"], observation["base"], run_id, Jsonb(request)),
        )
        ext = request.get("_external_ticket") or {}
        repo = (
            request.get("_repository_profile", {}).get("repository")
            or ext.get("repository")
            or "example/task-tracker-pilot"
        )
        snapshot = new_state(run_id, {**request, "scenario": "live", "budget": 10})
        snapshot.update(
            mode="live",
            state="queued",
            recovery_of=parent,
            repository=repo,
            pr=None,
            request_digest=request.get("_request_digest"),
        )
        if ext.get("backlog_item_id"):
            snapshot["backlog_item_id"] = ext["backlog_item_id"]
            snapshot["approved_revision"] = ext.get("approved_revision")
        conn.execute(
            "INSERT INTO run_snapshots(id,revision,payload) VALUES (%s,0,%s)", (run_id, Jsonb(snapshot))
        )
        if backlog_item_id:
            approved_rev = ext.get("approved_revision")
            conn.execute(
                """UPDATE backlog_items
                SET payload = jsonb_set(payload, '{run_id}', to_jsonb(%s::text), true)
                WHERE id=%s AND COALESCE((payload->>'approved_revision')::int, -1)=%s""",
                (run_id, backlog_item_id, approved_rev if approved_rev is not None else -1),
            )
    return run_id


def pending():
    with connection() as conn:
        return conn.execute(
            "SELECT run_id,request FROM pr_recoveries WHERE NOT started ORDER BY run_id"
        ).fetchall()


def started(run_id):
    with connection() as conn:
        conn.execute("UPDATE pr_recoveries SET started=true WHERE run_id=%s", (run_id,))


def open_runs():
    with connection() as conn:
        return [
            r[0]
            for r in conn.execute("""SELECT s.payload FROM run_snapshots s
            LEFT JOIN pr_observations p ON p.run_id=s.id
            WHERE s.payload->>'mode'='live' AND s.payload->'pr'->>'number' IS NOT NULL
            AND COALESCE(p.payload->>'state','') NOT IN ('pr_merged','pr_closed_unmerged')
            ORDER BY COALESCE(p.updated_at,s.updated_at) LIMIT 50""").fetchall()
        ]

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


def observe(run_id, value):
    with connection() as conn:
        conn.execute(
            """INSERT INTO pr_observations VALUES (%s,%s,now()) ON CONFLICT(run_id)
            DO UPDATE SET payload=excluded.payload,updated_at=now()""",
            (run_id, Jsonb(value)),
        )
    return value


def overlay(state):
    if not state or (not state.get("pr") and state.get("mode") != "live"):
        return state
    with connection() as conn:
        recovery = conn.execute(
            "SELECT run_id FROM pr_recoveries WHERE parent_id=%s ORDER BY base LIMIT 1", (state["id"],)
        ).fetchone()
        row = (
            conn.execute("SELECT payload FROM pr_observations WHERE run_id=%s", (state["id"],)).fetchone()
            if state.get("pr")
            else None
        )
    result = dict(state)
    if row:
        result["pr_lifecycle"] = row[0]
        if not row[0].get("error") and state["state"] in ("pr_opened", "merged"):
            result["state"] = row[0]["state"]
    if recovery:
        result["recovery_run_id"] = recovery[0]
    return result


def enqueue(parent, observation, request, run_id, *, backlog_item_id=None):
    from ..backlog.store import Conflict, locked
    from ..live.policy import GateError
    from ..product_owner import ensure_open

    with connection() as conn:
        locked(conn)
        conn.execute("SELECT pg_advisory_xact_lock(7392407)")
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

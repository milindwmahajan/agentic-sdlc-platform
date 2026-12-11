from datetime import datetime

from psycopg.types.json import Jsonb

from ..storage import connection
from .models import ExternalTicket, fingerprint, readiness

DEFAULTS = {"revision": 0, "mode": "manual_only", "trigger_label": "ready-for-ai", "poll_interval": 60}


def migrate(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS ticket_config (
        id integer PRIMARY KEY CHECK(id=1), payload jsonb NOT NULL)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS webhook_inbox (
        provider text NOT NULL, delivery_id text NOT NULL, event_type text NOT NULL,
        signature_verified boolean NOT NULL, payload_digest text NOT NULL,
        outcome text NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
        PRIMARY KEY(provider,delivery_id))""")
    conn.execute(
        "ALTER TABLE webhook_inbox ADD COLUMN IF NOT EXISTS repository text, ADD COLUMN IF NOT EXISTS ticket_key text, ADD COLUMN IF NOT EXISTS detail text"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS inbox_repository_recent ON webhook_inbox(repository,created_at DESC)"
    )
    conn.execute("INSERT INTO schema_versions VALUES (19) ON CONFLICT DO NOTHING")
    conn.execute("""CREATE TABLE IF NOT EXISTS external_tickets (
        repository text NOT NULL, provider text NOT NULL, external_id text NOT NULL,
        payload jsonb NOT NULL, observed_at timestamptz NOT NULL DEFAULT now(),
        PRIMARY KEY(repository,provider,external_id))""")
    conn.execute("""CREATE TABLE IF NOT EXISTS ticket_intakes (
        id text PRIMARY KEY, repository text NOT NULL, provider text NOT NULL,
        external_id text NOT NULL, content_digest text NOT NULL, ticket jsonb NOT NULL,
        source text NOT NULL, config_revision integer NOT NULL, status text NOT NULL,
        dispatch jsonb, reason text NOT NULL DEFAULT '', attempts integer NOT NULL DEFAULT 0,
        lease_until timestamptz, created_at timestamptz NOT NULL DEFAULT now(),
        UNIQUE(repository,provider,external_id,content_digest))""")
    conn.execute("""CREATE TABLE IF NOT EXISTS ticket_watcher_health (
        id integer PRIMARY KEY CHECK(id=1), payload jsonb NOT NULL,
        updated_at timestamptz NOT NULL DEFAULT now())""")
    conn.execute("INSERT INTO schema_versions VALUES (6) ON CONFLICT DO NOTHING")


def config(conn=None):
    from ..repositories.context import selected
    from ..repositories.models import PILOT

    repo = selected()
    if conn is None:
        with connection() as c:
            return config(c)
    if repo and repo != PILOT:
        row = conn.execute(
            "SELECT payload FROM repository_intake_config WHERE repository=%s", (repo,)
        ).fetchone()
    else:
        row = conn.execute("SELECT payload FROM ticket_config WHERE id=1").fetchone()
    return row[0] if row else dict(DEFAULTS)


def save_config(value, revision):
    with connection() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(7392405)")
        old = config(conn)
        if old["revision"] != revision:
            return None
        new = {**value, "revision": revision + 1}
        from ..repositories.context import selected
        from ..repositories.models import PILOT

        if selected() and selected() != PILOT:
            conn.execute(
                "INSERT INTO repository_intake_config VALUES (%s,%s) ON CONFLICT(repository) DO UPDATE SET payload=excluded.payload",
                (selected(), Jsonb(new)),
            )
            return new
        conn.execute(
            "INSERT INTO ticket_config VALUES (1,%s) ON CONFLICT(id) DO UPDATE SET payload=excluded.payload",
            (Jsonb(new),),
        )
        return new


def observe(t, source, delivery=None):
    """Inbox receipt, newest observation and unique planning intent commit atomically."""
    from ..backlog.store import locked

    with connection() as conn:
        # Match direct handoff lock order: backlog/epic governance, then intake.
        locked(conn)
        conn.execute("SELECT pg_advisory_xact_lock(7392405)")
        if delivery:
            row = conn.execute(
                "SELECT payload_digest,outcome FROM webhook_inbox WHERE provider=%s AND delivery_id=%s",
                (t.provider if t else delivery["provider"], delivery["id"]),
            ).fetchone()
            if row:
                if row[0] != delivery["digest"]:
                    raise ValueError("Delivery ID reused with a different payload")
                return {"outcome": "duplicate_delivery", "previous_outcome": row[1]}
        outcome = _observe(conn, t, source) if t else {"outcome": "ignored_event_or_scope"}
        if delivery:
            conn.execute(
                "INSERT INTO webhook_inbox(provider,delivery_id,event_type,signature_verified,payload_digest,outcome,repository,ticket_key,detail) VALUES (%s,%s,%s,true,%s,%s,%s,%s,%s)",
                (
                    delivery["provider"],
                    delivery["id"],
                    delivery["event"],
                    delivery["digest"],
                    outcome["outcome"],
                    t.repository if t else delivery.get("repository"),
                    t.key if t else None,
                    outcome.get("reason") or ". ".join(outcome.get("readiness", {}).get("reasons", [])),
                ),
            )
        return outcome


def _observe(conn, t, source):
    from ..repositories.context import current

    identity = (t.repository, t.provider, t.external_id)
    old = conn.execute(
        "SELECT payload FROM external_tickets WHERE repository=%s AND provider=%s AND external_id=%s",
        identity,
    ).fetchone()
    if old:
        previous = ExternalTicket(**old[0])
        if datetime.fromisoformat(t.updated_at) < datetime.fromisoformat(previous.updated_at):
            return {"outcome": "stale_event"}
    conn.execute(
        """INSERT INTO external_tickets VALUES (%s,%s,%s,%s,now())
        ON CONFLICT(repository,provider,external_id) DO UPDATE SET payload=excluded.payload,observed_at=now()""",
        (*identity, Jsonb(t.model_dump())),
    )
    policy = config(conn)
    ready = readiness(t)
    if not ready["ready"]:
        return {"outcome": "not_ready", "readiness": ready}
    if source != "manual" and (
        policy["mode"] != "auto_plan_on_ready_label" or policy["trigger_label"] not in t.labels
    ):
        reason = (
            "Automatic intake was disabled at receipt."
            if policy["mode"] == "manual_only"
            else f"Apply the {policy['trigger_label']} label to request planning."
        )
        return {"outcome": "not_triggered", "readiness": ready, "reason": reason}
    from ..backlog.dependencies import gate_ticket

    try:
        t = gate_ticket(t, conn)
    except ValueError as exc:
        return {"outcome": "dependency_blocked", "reason": str(exc)}
    key = fingerprint([*identity, t.content_digest])
    run_id = "ticket-" + key
    added = conn.execute(
        """INSERT INTO ticket_intakes(id,repository,provider,external_id,content_digest,ticket,source,config_revision,status,repository_profile)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,'queued',%s) ON CONFLICT DO NOTHING RETURNING id""",
        (
            run_id,
            *identity,
            t.content_digest,
            Jsonb(t.model_dump()),
            source,
            policy["revision"],
            Jsonb(current.get()) if current.get() else None,
        ),
    ).fetchone()
    return {"outcome": "queued" if added else "duplicate_ticket", "id": run_id, "readiness": ready}


def latest(t):
    with connection() as conn:
        row = conn.execute(
            "SELECT payload FROM external_tickets WHERE repository=%s AND provider=%s AND external_id=%s",
            (t["repository"], t["provider"], t["external_id"]),
        ).fetchone()
        return row[0] if row else None


def list_intakes():
    from ..repositories.context import selected

    repo = selected()
    with connection() as conn:
        rows = conn.execute(
            """SELECT i.id,i.ticket,i.status,i.reason,s.payload->>'state' FROM ticket_intakes i
            LEFT JOIN run_snapshots s ON s.id=i.id WHERE (%s::text IS NULL OR i.repository=%s) ORDER BY i.created_at DESC LIMIT 100""",
            (repo, repo),
        ).fetchall()
    return [{"id": r[0], "ticket": r[1], "status": r[4] or r[2], "reason": r[3]} for r in rows]


def claim():
    with connection() as conn:
        row = conn.execute("""SELECT id,ticket,source,config_revision,dispatch,repository_profile FROM ticket_intakes
            WHERE status IN ('queued','dispatching') AND (lease_until IS NULL OR lease_until < now())
            ORDER BY created_at FOR UPDATE SKIP LOCKED LIMIT 1""").fetchone()
        if not row:
            return None
        conn.execute(
            "UPDATE ticket_intakes SET lease_until=now()+interval '90 seconds',attempts=attempts+1 WHERE id=%s",
            (row[0],),
        )
        return dict(zip(("id", "ticket", "source", "config_revision", "dispatch", "repository_profile"), row))


def finish(run_id, status, reason="", dispatch=None):
    with connection() as conn:
        if status == "blocked":
            conn.execute("DELETE FROM live_run_slot WHERE run_id=%s", (run_id,))
            conn.execute("DELETE FROM repository_run_slots WHERE run_id=%s", (run_id,))
        conn.execute(
            """UPDATE ticket_intakes SET status=%s,reason=%s,dispatch=COALESCE(dispatch,%s),
            lease_until=CASE WHEN %s='queued' THEN now()+interval '15 seconds' ELSE NULL END WHERE id=%s""",
            (status, reason, Jsonb(dispatch) if dispatch else None, status, run_id),
        )


def watcher(value=None):
    with connection() as conn:
        if value is not None:
            conn.execute(
                "INSERT INTO ticket_watcher_health VALUES(1,%s,now()) ON CONFLICT(id) DO UPDATE SET payload=excluded.payload,updated_at=now()",
                (Jsonb(value),),
            )
        row = conn.execute(
            "SELECT payload,updated_at > now()-interval '45 seconds' FROM ticket_watcher_health WHERE id=1"
        ).fetchone()
        return (
            {**row[0], "healthy": row[1]} if row else {"healthy": False, "message": "Watcher has not started"}
        )


def freeze_dispatch(run_id, dispatch):
    """Concurrent recovery workers must use the first persisted model/input snapshot."""
    with connection() as conn:
        return conn.execute(
            "UPDATE ticket_intakes SET dispatch=COALESCE(dispatch,%s),status='dispatching' WHERE id=%s RETURNING dispatch",
            (Jsonb(dispatch), run_id),
        ).fetchone()[0]


def recent_deliveries(repository):
    with connection() as conn:
        rows = conn.execute(
            """SELECT provider,event_type,ticket_key,created_at,outcome,detail FROM webhook_inbox
               WHERE repository=%s ORDER BY created_at DESC,delivery_id DESC LIMIT 30""",
            (repository,),
        )
        return [
            dict(zip(("provider", "event", "key", "received_at", "outcome", "detail"), row, strict=True))
            for row in rows
        ]

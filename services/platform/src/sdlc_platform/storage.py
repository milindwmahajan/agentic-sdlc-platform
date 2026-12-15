import os
import re
from contextlib import nullcontext

import psycopg
from psycopg.types.json import Jsonb


def connection():
    return psycopg.connect(os.environ["DATABASE_URL"], connect_timeout=5)


def migrate():
    with connection() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(7392401)")
        conn.execute("CREATE TABLE IF NOT EXISTS schema_versions (version integer PRIMARY KEY)")
        conn.execute("""CREATE TABLE IF NOT EXISTS run_snapshots (
            id text PRIMARY KEY, revision integer NOT NULL, payload jsonb NOT NULL,
            updated_at timestamptz NOT NULL DEFAULT now())""")
        conn.execute("INSERT INTO schema_versions VALUES (1) ON CONFLICT DO NOTHING")
        conn.execute("""CREATE TABLE IF NOT EXISTS live_runner_health (
            id integer PRIMARY KEY CHECK (id=1), payload jsonb NOT NULL,
            updated_at timestamptz NOT NULL DEFAULT now())""")
        conn.execute("""CREATE TABLE IF NOT EXISTS live_run_slot (
            id integer PRIMARY KEY CHECK (id=1), run_id text NOT NULL, request_digest text NOT NULL)""")
        conn.execute("INSERT INTO schema_versions VALUES (2) ON CONFLICT DO NOTHING")
        conn.execute("""CREATE TABLE IF NOT EXISTS diagnostic_events (
            id bigserial PRIMARY KEY, run_id text NOT NULL, diagnostic_id text NOT NULL,
            payload jsonb NOT NULL, created_at timestamptz NOT NULL DEFAULT now())""")
        conn.execute("CREATE INDEX IF NOT EXISTS diagnostic_run_idx ON diagnostic_events(run_id, id)")
        conn.execute("INSERT INTO schema_versions VALUES (3) ON CONFLICT DO NOTHING")
        conn.execute(
            "CREATE TABLE IF NOT EXISTS model_profiles (id integer PRIMARY KEY CHECK(id=1), revision integer NOT NULL, payload jsonb NOT NULL)"
        )
        conn.execute("INSERT INTO schema_versions VALUES (4) ON CONFLICT DO NOTHING")
        conn.execute(
            "CREATE TABLE IF NOT EXISTS merge_policy (id integer PRIMARY KEY CHECK(id=1), revision integer NOT NULL, mode text NOT NULL CHECK(mode IN ('manual','automatic')))"
        )
        conn.execute("INSERT INTO schema_versions VALUES (5) ON CONFLICT DO NOTHING")
        from .tickets.store import migrate as migrate_tickets

        migrate_tickets(conn)
        from .backlog.store import migrate as migrate_backlog

        migrate_backlog(conn)
        from .prs.store import migrate as migrate_prs

        migrate_prs(conn)
        from .repositories.store import migrate as migrate_repositories

        migrate_repositories(conn)
        from .retrieval import migrate as migrate_context

        migrate_context(conn)
        from .auth import migrate as migrate_auth

        migrate_auth(conn)
        from .governance import migrate as migrate_governance

        migrate_governance(conn)
        conn.execute("""CREATE TABLE IF NOT EXISTS run_traces (
            run_id text PRIMARY KEY,
            provider text NOT NULL DEFAULT 'langsmith',
            trace_id text NOT NULL,
            project text NOT NULL,
            trace_url text,
            trace_mode text NOT NULL,
            dotted_order text,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now())""")
        conn.execute("ALTER TABLE run_traces ADD COLUMN IF NOT EXISTS dotted_order text")
        conn.execute("INSERT INTO schema_versions VALUES (14) ON CONFLICT DO NOTHING")
        conn.execute("INSERT INTO schema_versions VALUES (16) ON CONFLICT DO NOTHING")
        from .dispatch import migrate as migrate_dispatch

        migrate_dispatch(conn)
        from .product_owner import migrate as migrate_product_owner

        migrate_product_owner(conn)
        from .live.ledger import migrate as migrate_spend

        migrate_spend(conn)
        conn.execute("INSERT INTO schema_versions VALUES (20) ON CONFLICT DO NOTHING")
        conn.execute("""CREATE TABLE IF NOT EXISTS model_endpoints (
            id text PRIMARY KEY,
            display_name text NOT NULL,
            base_url text NOT NULL,
            auth_required boolean NOT NULL DEFAULT true,
            created_at timestamptz NOT NULL DEFAULT now())""")
        conn.execute("""CREATE TABLE IF NOT EXISTS custom_models (
            id text PRIMARY KEY,
            provider text NOT NULL,
            model text NOT NULL,
            reasoning_effort text,
            endpoint_id text,
            display_label text,
            enabled boolean NOT NULL DEFAULT true,
            created_at timestamptz NOT NULL DEFAULT now())""")
        conn.execute("INSERT INTO schema_versions VALUES (15) ON CONFLICT DO NOTHING")


def save_snapshot(snapshot: dict):
    with connection() as conn:
        approval = snapshot.get("plan_approval")
        if approval:
            from .auth import actor
            from .governance import record

            conn.execute("SELECT pg_advisory_xact_lock(7392412)")
            existing = conn.execute(
                "SELECT payload FROM run_snapshots WHERE id=%s", (snapshot["id"],)
            ).fetchone()
            old = existing[0] if existing else {}
            for field, action in (
                ("plan_approval", "approve_plan"),
                ("retry_authorization", "retry_reviews"),
            ):
                decision = snapshot.get(field)
                if (
                    decision
                    and snapshot["revision"] >= old.get("revision", -1)
                    and old.get(field) != decision
                ):
                    token = actor.set(decision.get("actor") or {"label": "unknown", "session": None})
                    try:
                        record(conn, "run:" + snapshot["id"], action, decision)
                    finally:
                        actor.reset(token)
        conn.execute(
            """INSERT INTO run_snapshots(id,revision,payload) VALUES (%s,%s,%s)
            ON CONFLICT(id) DO UPDATE SET revision=excluded.revision,payload=excluded.payload,
            updated_at=now() WHERE run_snapshots.revision <= excluded.revision""",
            (snapshot["id"], snapshot["revision"], Jsonb(snapshot)),
        )
        if snapshot.get("mode") == "live" and snapshot["state"] in {
            "pr_opened",
            "merged",
            "merge_unconfirmed",
            "needs_attention",
            "cancelled",
            "expired",
        }:
            conn.execute("DELETE FROM live_run_slot WHERE run_id=%s", (snapshot["id"],))
            conn.execute("DELETE FROM repository_run_slots WHERE run_id=%s", (snapshot["id"],))


def reserve_live_run(run_id: str, fingerprint: str, repository=None, transaction=None) -> bool:
    from .repositories.context import selected
    from .repositories.models import PILOT

    repo = repository or selected()
    with nullcontext(transaction) if transaction is not None else connection() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(7392402)")
        if repo is None:
            old = conn.execute("SELECT run_id, request_digest FROM live_run_slot WHERE id=1").fetchone()
            other = conn.execute(
                "SELECT run_id,request_digest FROM repository_run_slots WHERE repository=%s", (PILOT,)
            ).fetchone()
            if old or other:
                return (old or other) == (run_id, fingerprint)
            conn.execute("INSERT INTO live_run_slot VALUES (1,%s,%s)", (run_id, fingerprint))
            return True
        if repo == PILOT:
            legacy = conn.execute("SELECT run_id,request_digest FROM live_run_slot WHERE id=1").fetchone()
            if legacy and legacy != (run_id, fingerprint):
                return False
        old = conn.execute(
            "SELECT run_id,request_digest FROM repository_run_slots WHERE repository=%s", (repo,)
        ).fetchone()
        if old:
            return old == (run_id, fingerprint)
        conn.execute("INSERT INTO repository_run_slots VALUES (%s,%s,%s)", (repo, run_id, fingerprint))
        return True


def get_snapshot(run_id: str) -> dict | None:
    with connection() as conn:
        row = conn.execute("SELECT payload FROM run_snapshots WHERE id=%s", (run_id,)).fetchone()
    return row[0] if row else None


def runner_health(value: dict | None = None) -> dict:
    with connection() as conn:
        if value is not None:
            conn.execute(
                """INSERT INTO live_runner_health VALUES (1,%s,now())
                ON CONFLICT(id) DO UPDATE SET payload=excluded.payload, updated_at=now()""",
                (Jsonb(value),),
            )
        row = conn.execute(
            "SELECT payload, updated_at > now() - interval '45 seconds' FROM live_runner_health WHERE id=1"
        ).fetchone()
    if not row or not row[1]:
        return {"ready": False, "reason": "Live runner is not running or its heartbeat is stale"}
    from .repositories.context import current

    state = row[0]
    project = current.get()
    if project and state.get("model_config"):
        # Match the limits that the worker will validate inside the repository scope.
        for field in ("max_calls", "max_completion_tokens", "max_context_bytes", "max_repairs"):
            if field in project:
                key = "max_output_tokens" if field == "max_completion_tokens" else field
                state["model_config"][key] = project[field]
    return state


def list_snapshots():
    from .repositories.context import selected
    from .repositories.models import PILOT

    repo = selected()
    with connection() as conn:
        rows = conn.execute(
            """SELECT payload FROM run_snapshots
            WHERE (%s::text IS NULL OR payload->>'mode'!='live' OR COALESCE(payload->>'repository',%s)=%s)
            ORDER BY updated_at DESC LIMIT 100""",
            (repo, PILOT, repo),
        ).fetchall()
    return [row[0] for row in rows]


if __name__ == "__main__":
    migrate()


def save_diagnostic(record):
    with connection() as conn:
        conn.execute("SET LOCAL statement_timeout = '2s'")
        conn.execute(
            "INSERT INTO diagnostic_events(run_id, diagnostic_id, payload) VALUES (%s,%s,%s)",
            (record["run_id"], record["diagnostic_id"], Jsonb(record)),
        )


def diagnostic_events(run_id):
    with connection() as conn:
        rows = conn.execute(
            "SELECT payload FROM diagnostic_events WHERE run_id=%s ORDER BY id DESC LIMIT 500",
            (run_id,),
        ).fetchall()
    return [row[0] for row in reversed(rows)]


def prune_diagnostics():
    with connection() as conn:
        conn.execute("SET LOCAL statement_timeout = '2s'")
        conn.execute("""DELETE FROM diagnostic_events WHERE created_at < now() - interval '7 days'
            OR id <= (SELECT id FROM diagnostic_events ORDER BY id DESC OFFSET 99999 LIMIT 1)""")


def get_model_profile():
    with connection() as conn:
        row = conn.execute("SELECT revision,payload FROM model_profiles WHERE id=1").fetchone()
    from .repositories.context import current

    saved = {"revision": row[0], **row[1]} if row else {"revision": 0, "selection": None}
    project = current.get() or {}
    if project.get("model_selection"):
        return {
            **saved,
            "global_selection": saved["selection"],
            "selection": project["model_selection"],
            "project_override": project["repository"],
        }
    return saved


def save_model_profile(selection, expected_revision):
    with connection() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(7392403)")
        row = conn.execute("SELECT revision FROM model_profiles WHERE id=1").fetchone()
        revision = row[0] if row else 0
        if expected_revision != revision:
            return None
        conn.execute(
            "INSERT INTO model_profiles VALUES (1,%s,%s) ON CONFLICT(id) DO UPDATE SET revision=excluded.revision,payload=excluded.payload",
            (revision + 1, Jsonb({"selection": selection})),
        )
    return {"revision": revision + 1, "selection": selection}


def get_merge_policy():
    with connection() as conn:
        row = conn.execute("SELECT revision,mode FROM merge_policy WHERE id=1").fetchone()
    return {"revision": row[0], "mode": row[1]} if row else {"revision": 0, "mode": "manual"}


def save_merge_policy(mode, expected_revision):
    with connection() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(7392404)")
        row = conn.execute("SELECT revision FROM merge_policy WHERE id=1").fetchone()
        revision = row[0] if row else 0
        if revision != expected_revision:
            return None
        conn.execute(
            "INSERT INTO merge_policy VALUES (1,%s,%s) ON CONFLICT(id) DO UPDATE SET revision=excluded.revision,mode=excluded.mode",
            (revision + 1, mode),
        )
        from .governance import record

        record(conn, "merge-policy", "update", {"revision": revision + 1, "mode": mode})
    return {"revision": revision + 1, "mode": mode}


def save_run_trace(
    run_id: str,
    trace_id: str,
    project: str,
    trace_url: str | None,
    trace_mode: str,
    dotted_order: str | None = None,
    *,
    provider: str = "langsmith",
) -> None:
    with connection() as conn:
        conn.execute(
            """INSERT INTO run_traces(run_id, provider, trace_id, project, trace_url, trace_mode, dotted_order)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT(run_id) DO UPDATE SET
                provider=excluded.provider,
                trace_id=excluded.trace_id,
                project=excluded.project,
                trace_url=COALESCE(excluded.trace_url, run_traces.trace_url),
                trace_mode=excluded.trace_mode,
                dotted_order=COALESCE(excluded.dotted_order, run_traces.dotted_order),
                updated_at=now()""",
            (run_id, provider, trace_id, project, trace_url, trace_mode, dotted_order),
        )


def get_run_trace_dotted_order(run_id: str) -> str | None:
    with connection() as conn:
        row = conn.execute("SELECT dotted_order FROM run_traces WHERE run_id=%s", (run_id,)).fetchone()
    return row[0] if row and row[0] else None


def get_run_trace(run_id: str) -> dict | None:
    with connection() as conn:
        row = conn.execute(
            "SELECT provider, trace_id, project, trace_url, trace_mode FROM run_traces WHERE run_id=%s",
            (run_id,),
        ).fetchone()
    if not row:
        return None
    return {
        "provider": row[0],
        "trace_id": row[1],
        "project": row[2],
        "trace_url": row[3],
        "trace_mode": row[4],
    }


def trace_overlay(state: dict | None) -> dict | None:
    if not state or not state.get("id"):
        return state
    try:
        if not os.environ.get("DATABASE_URL"):
            return state
        trace = get_run_trace(state["id"])
    except Exception:  # noqa: BLE001 -- optional trace metadata must never fail run reads
        return state
    if not trace:
        return state
    return {**state, "trace": trace}


def list_model_endpoints() -> list[dict]:
    if not os.environ.get("DATABASE_URL"):
        return []
    try:
        with connection() as conn:
            rows = conn.execute(
                "SELECT id, display_name, base_url, auth_required FROM model_endpoints ORDER BY display_name, id"
            ).fetchall()
    except psycopg.Error:
        return []
    return [
        {"id": row[0], "display_name": row[1], "base_url": row[2], "auth_required": bool(row[3])}
        for row in rows
    ]


def save_model_endpoint(endpoint_id: str, display_name: str, base_url: str, auth_required: bool) -> dict:
    from .live.policy import GateError

    with connection() as conn:
        conn.execute("LOCK TABLE model_endpoints IN SHARE ROW EXCLUSIVE MODE")
        slot = re.sub(r"[^A-Z0-9]+", "_", endpoint_id.upper()).strip("_")
        for other, url in conn.execute("SELECT id, base_url FROM model_endpoints"):
            if other == endpoint_id and url != base_url:
                raise GateError("Choose a new endpoint ID for a different base URL")
            if other != endpoint_id and re.sub(r"[^A-Z0-9]+", "_", other.upper()).strip("_") == slot:
                raise GateError("Endpoint ID overlaps an existing credential slot. Choose another ID.")
        conn.execute(
            """INSERT INTO model_endpoints(id, display_name, base_url, auth_required)
            VALUES (%s, %s, %s, %s)
            ON CONFLICT(id) DO UPDATE SET
                display_name=excluded.display_name,
                base_url=excluded.base_url,
                auth_required=excluded.auth_required""",
            (endpoint_id, display_name, base_url, auth_required),
        )
    return {
        "id": endpoint_id,
        "display_name": display_name,
        "base_url": base_url,
        "auth_required": auth_required,
    }


def delete_model_endpoint(endpoint_id: str) -> bool:
    with connection() as conn:
        conn.execute("DELETE FROM custom_models WHERE endpoint_id=%s", (endpoint_id,))
        deleted = conn.execute("DELETE FROM model_endpoints WHERE id=%s", (endpoint_id,)).rowcount
    return bool(deleted)


def list_custom_models(enabled_only: bool = False) -> list[dict]:
    if not os.environ.get("DATABASE_URL"):
        return []
    query = (
        "SELECT id, provider, model, reasoning_effort, endpoint_id, display_label, enabled "
        "FROM custom_models" + (" WHERE enabled=true" if enabled_only else "") + " ORDER BY created_at, id"
    )
    try:
        with connection() as conn:
            rows = conn.execute(query).fetchall()
    except psycopg.Error:
        return []
    return [
        {
            "id": row[0],
            "provider": row[1],
            "model": row[2],
            **({"reasoning_effort": row[3]} if row[3] else {}),
            **({"endpoint_id": row[4]} if row[4] else {}),
            **({"display_label": row[5]} if row[5] else {}),
            "enabled": bool(row[6]),
        }
        for row in rows
    ]


def save_custom_model(
    model_id: str,
    provider: str,
    model: str,
    reasoning_effort: str | None = None,
    endpoint_id: str | None = None,
    display_label: str | None = None,
) -> dict:
    with connection() as conn:
        conn.execute(
            """INSERT INTO custom_models(id, provider, model, reasoning_effort, endpoint_id, display_label, enabled)
            VALUES (%s, %s, %s, %s, %s, %s, true)
            ON CONFLICT(id) DO UPDATE SET
                provider=excluded.provider,
                model=excluded.model,
                reasoning_effort=excluded.reasoning_effort,
                endpoint_id=excluded.endpoint_id,
                display_label=excluded.display_label,
                enabled=true""",
            (model_id, provider, model, reasoning_effort, endpoint_id, display_label),
        )
    return {
        "id": model_id,
        "provider": provider,
        "model": model,
        **({"reasoning_effort": reasoning_effort} if reasoning_effort else {}),
        **({"endpoint_id": endpoint_id} if endpoint_id else {}),
        **({"display_label": display_label} if display_label else {}),
        "enabled": True,
    }


def delete_custom_model(model_id: str) -> bool:
    with connection() as conn:
        deleted = conn.execute("DELETE FROM custom_models WHERE id=%s", (model_id,)).rowcount
    return bool(deleted)

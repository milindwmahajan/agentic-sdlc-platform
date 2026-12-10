"""Durable direct-run dispatch. A reserved slot always has a recoverable intent.

A timeout never releases a slot or changes the workflow ID. The reconciler first
asks Temporal whether the original workflow exists before attempting to start it.
"""

import asyncio
from contextlib import nullcontext
from datetime import UTC, datetime

from psycopg.types.json import Jsonb
from temporalio.common import WorkflowIDReusePolicy
from temporalio.exceptions import WorkflowAlreadyStartedError
from temporalio.service import RPCError, RPCStatusCode

from .storage import connection, reserve_live_run


def migrate(c):
    c.execute("""CREATE TABLE IF NOT EXISTS live_dispatch_outbox (
        run_id text PRIMARY KEY, repository text, request_digest text NOT NULL,
        payload jsonb NOT NULL, status text NOT NULL DEFAULT 'pending',
        reason text NOT NULL DEFAULT '', lease_until timestamptz,
        created_at timestamptz NOT NULL DEFAULT now())""")
    c.execute("INSERT INTO schema_versions VALUES (17) ON CONFLICT DO NOTHING")


def get(run_id):
    with connection() as c:
        row = c.execute(
            "SELECT payload,request_digest,status,reason FROM live_dispatch_outbox WHERE run_id=%s", (run_id,)
        ).fetchone()
        return dict(zip(("payload", "request_digest", "status", "reason"), row)) if row else None


def enqueue(run_id, fingerprint, payload):
    from .repositories.context import selected

    with connection() as c:
        c.execute("SELECT pg_advisory_xact_lock(7392402)")
        old = c.execute(
            "SELECT request_digest FROM live_dispatch_outbox WHERE run_id=%s", (run_id,)
        ).fetchone()
        if old:
            if old[0] != fingerprint:
                raise ValueError("Idempotency key belongs to different input")
            return True
        if not reserve_live_run(run_id, fingerprint, transaction=c):
            return False
        c.execute(
            "INSERT INTO live_dispatch_outbox(run_id,repository,request_digest,payload) VALUES(%s,%s,%s,%s)",
            (run_id, selected(), fingerprint, Jsonb(payload)),
        )
        from .domain import new_state
        from .repositories.models import PILOT

        pending = new_state(run_id, {**payload, "scenario": "live", "budget": 10})
        pending.update(
            mode="live",
            state="queued",
            repository=selected() or payload.get("repository", PILOT),
            request_digest=fingerprint,
            dispatch_status="pending",
            model_config=payload.get("_model_config"),
        )
        pending["events"] = [
            {
                "sequence": 0,
                "state": "queued",
                "message": "Request saved; waiting for durable workflow dispatch.",
                "timestamp": datetime.now(UTC).isoformat(),
                "generation": 1,
            }
        ]
        c.execute(
            "INSERT INTO run_snapshots(id,revision,payload) VALUES(%s,0,%s) ON CONFLICT DO NOTHING",
            (run_id, Jsonb(pending)),
        )
        return True


def claim(run_id=None):
    with connection() as c:
        row = c.execute(
            """SELECT run_id,payload FROM live_dispatch_outbox
            WHERE status='pending' AND (lease_until IS NULL OR lease_until<now())
            AND (%s::text IS NULL OR run_id=%s)
            ORDER BY created_at FOR UPDATE SKIP LOCKED LIMIT 1""",
            (run_id, run_id),
        ).fetchone()
        if row:
            c.execute(
                "UPDATE live_dispatch_outbox SET lease_until=now()+interval '90 seconds' WHERE run_id=%s",
                (row[0],),
            )
        return row


def finish(run_id, status, reason=""):
    with connection() as c:
        c.execute(
            "UPDATE live_dispatch_outbox SET status=%s,reason=%s,lease_until=CASE WHEN %s='pending' THEN now()+interval '15 seconds' ELSE NULL END WHERE run_id=%s",
            (status, reason, status, run_id),
        )
        if status in {"blocked", "conflict"}:
            c.execute(
                "UPDATE run_snapshots SET payload=payload || %s || jsonb_build_object('events',COALESCE(payload->'events','[]'::jsonb) || %s::jsonb),updated_at=now() WHERE id=%s AND revision=0",
                (
                    Jsonb({"state": "needs_attention", "dispatch_status": status, "dispatch_reason": reason}),
                    Jsonb(
                        [
                            {
                                "sequence": 1,
                                "state": "needs_attention",
                                "message": reason,
                                "timestamp": datetime.now(UTC).isoformat(),
                                "generation": 1,
                            }
                        ]
                    ),
                    run_id,
                ),
            )
        if status == "blocked":
            c.execute("DELETE FROM repository_run_slots WHERE run_id=%s", (run_id,))
            c.execute("DELETE FROM live_run_slot WHERE run_id=%s", (run_id,))


async def dispatch_one(client, run_id=None):
    from .live.policy import GateError
    from .repositories.context import require_ready, scope

    row = await asyncio.to_thread(claim, run_id)
    if not row:
        return
    key, payload = row
    try:
        # NOT_FOUND is the only response authorizing a new start. Transport errors
        # retain the reservation and intent, including after an ambiguous start.
        try:
            handle = client.get_workflow_handle(key)
            description = await handle.describe()
        except RPCError as exc:
            if exc.status != RPCStatusCode.NOT_FOUND:
                raise
        else:
            from temporalio.client import WorkflowExecutionStatus

            from .storage import save_snapshot

            completed = description.status == WorkflowExecutionStatus.COMPLETED
            actual = await handle.result() if completed else await handle.query("snapshot")
            if not actual or actual.get("request_digest") != payload["_request_digest"]:
                await asyncio.to_thread(
                    finish,
                    key,
                    "conflict",
                    "Existing workflow identity does not match this request; operator review required",
                )
                return
            if completed:
                await asyncio.to_thread(save_snapshot, actual)
            await asyncio.to_thread(finish, key, "started")
            return
        profile = payload.get("_repository_profile")
        with scope(profile) if profile else nullcontext():
            try:
                await asyncio.to_thread(require_ready)
            except GateError as exc:
                await asyncio.to_thread(finish, key, "blocked", str(exc))
                return
        try:
            await client.start_workflow(
                "LiveWorkflow",
                payload,
                id=key,
                task_queue="sdlc-live",
                id_reuse_policy=WorkflowIDReusePolicy.REJECT_DUPLICATE,
            )
        except WorkflowAlreadyStartedError:
            # Reconcile identity on the next attempt; never trust an ID collision.
            await asyncio.to_thread(finish, key, "pending", "Workflow exists; verifying request identity")
            return
        await asyncio.to_thread(finish, key, "started")
    except Exception:  # noqa: BLE001 -- ambiguous start remains durable, no new identity or model call
        await asyncio.to_thread(
            finish, key, "pending", "Dispatch unconfirmed; reconciling the original workflow ID"
        )

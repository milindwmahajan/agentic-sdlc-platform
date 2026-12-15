"""Shared Studio spend controls. PostgreSQL owns admission, never the browser."""

import json
import os
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_CEILING, Decimal

from temporalio import activity

from ..analytics_pricing import RATE_VERSION, RATES, price_id, recorded_cost_range
from ..storage import connection
from .policy import GateError, LocalModelBlock

LOCK = 7392445
MICROS = 1_000_000


def migrate(db):
    db.execute("""CREATE TABLE IF NOT EXISTS model_spend(
        operation text PRIMARY KEY, repository text, epic text, role text NOT NULL,
        provider text NOT NULL, model text NOT NULL, rate_version text NOT NULL,
        held bigint NOT NULL CHECK (held > 0), settled bigint CHECK (settled >= 0),
        disputed boolean NOT NULL DEFAULT false, created_at timestamptz NOT NULL DEFAULT now())""")


def limits():
    raw = [os.getenv("SDLC_" + key + "BUDGET_CENTS", "") for key in ("", "PROJECT_", "EPIC_")]
    if not any(raw):
        return {}
    if not raw[0] or any(v and (not v.isascii() or not v.isdecimal() or len(v) > 9) for v in raw):
        raise LocalModelBlock("Invalid cumulative limits. Set a whole number of cents for the Studio budget.")
    return {k: int(v) * 10000 for k, v in zip(("studio", "repository", "epic"), raw, strict=True) if v}


def totals(db, repo=None, epic=None):
    return db.execute(
        """SELECT COALESCE(sum(settled),0)::bigint,
        COALESCE(sum(held) FILTER(WHERE settled IS NULL),0)::bigint,
        count(*) FILTER(WHERE settled IS NULL), count(*) FILTER(WHERE disputed)
        FROM model_spend WHERE (%s::text IS NULL OR repository=%s)
        AND (%s::text IS NULL OR epic=%s)""",
        (repo, repo, epic, epic),
    ).fetchone()


def expired():
    return datetime.now(UTC).date() > date.fromisoformat(RATE_VERSION) + timedelta(days=90)


def status():
    caps = limits()
    if not caps:
        return {"status": "off"}
    with connection() as db:
        paid, held, pending, disputes = totals(db)
    left = caps["studio"] - paid - held
    return {
        "status": "blocked" if expired() or disputes or left <= 0 else "warning" if pending else "ok",
        "limits": caps,
        "settled": paid,
        "held": held,
        "remaining": max(0, left),
        "pending": pending,
        "disputes": disputes,
        "rate_version": RATE_VERSION,
    }


def ceiling(provider, request):
    rates = RATES.get(provider, {}).get(price_id(provider, request.model))
    if not rates or request.base_url:
        raise LocalModelBlock("No approved direct price for this endpoint. Capped inference blocked.")
    base, output, _ = (Decimal(str(x)) for x in rates)
    # Include UTF-8 source, response schema and framing. Reserve the highest cache-write tier.
    size = (
        len(request.system.encode())
        + len(request.user.encode())
        + len(json.dumps(request.response_schema).encode())
        + 32768
    )
    if size > 200000:
        base *= 2
        output *= Decimal("1.5")
    return int(
        (size * base * Decimal("2.5") + request.max_output_tokens * output).to_integral_value(
            rounding=ROUND_CEILING
        )
    )


def reserve(provider, request, role, scope):
    caps = limits()
    if not caps:
        return None
    if expired():
        raise LocalModelBlock("Studio reference pricing expired. Review rates before paid execution.")
    op = scope.get("job")
    if activity.in_activity():
        info = activity.info()
        op = json.dumps([info.workflow_id, info.workflow_run_id, info.activity_id])
    if not op:
        raise LocalModelBlock(
            "Capped calls require a durable Studio operation. Standalone trials are disabled."
        )
    amount = ceiling(provider, request)
    repo, epic = scope.get("repository"), scope.get("epic")
    with connection() as db:
        db.execute("SELECT pg_advisory_xact_lock(%s)", (LOCK,))
        if item := scope.get("item"):
            row = db.execute("SELECT payload->>'epic_id' FROM backlog_items WHERE id=%s", (item,)).fetchone()
            if not row:
                raise LocalModelBlock("Cannot resolve the ticket budget. Refresh the backlog.")
            epic = row[0]
        if db.execute("SELECT 1 FROM model_spend WHERE operation=%s", (op,)).fetchone():
            raise GateError("Prior model dispatch recorded. Reconcile the original call before retrying.")
        for key, r, e in (("studio", None, None), ("repository", repo, None), ("epic", None, epic)):
            if key not in caps or (key == "epic" and not epic):
                continue
            paid, held, _, disputes = totals(db, r, e)
            if disputes or paid + held + amount > caps[key]:
                raise LocalModelBlock(
                    f"Insufficient {key} budget or disputed usage. Check System Health. No new call sent."
                )
        db.execute(
            """INSERT INTO model_spend(operation,repository,epic,role,provider,model,rate_version,held)
         VALUES(%s,%s,%s,%s,%s,%s,%s,%s)""",
            (op, repo, epic, role, provider, request.model, RATE_VERSION, amount),
        )
    return op


def settle(op, provider, model, result):
    if not op:
        return
    prices = recorded_cost_range(
        {"model_usage": [{"provider": provider, "model": model, "usage": result.usage}]}
    )
    mismatch = price_id(provider, result.model) != price_id(provider, model)
    amount = (
        None
        if not prices or mismatch
        else int((Decimal(str(prices[1])) * MICROS).to_integral_value(rounding=ROUND_CEILING))
    )
    with connection() as db:
        db.execute("SELECT pg_advisory_xact_lock(%s)", (LOCK,))
        db.execute(
            """UPDATE model_spend SET settled=%s, disputed=(%s OR COALESCE(%s::bigint>held,false))
            WHERE operation=%s AND settled IS NULL AND NOT disputed""",
            (amount, mismatch, amount, op),
        )

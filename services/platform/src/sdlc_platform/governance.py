"""Transactional governance attribution and a SHA-256 event chain."""

from datetime import UTC, datetime

from psycopg.types.json import Jsonb

from .auth import actor
from .domain import digest


def attribution():
    return {
        "actor": actor.get() or {"label": "system", "session": None},
        "timestamp": datetime.now(UTC).isoformat(),
    }


def migrate(c):
    c.execute("""CREATE TABLE IF NOT EXISTS governance_events (
        sequence bigserial PRIMARY KEY, resource text NOT NULL, payload jsonb NOT NULL,
        previous_digest text NOT NULL, digest text NOT NULL)""")
    c.execute("INSERT INTO schema_versions VALUES (12) ON CONFLICT DO NOTHING")


def record(c, resource, action, details):
    c.execute("SELECT pg_advisory_xact_lock(7392412)")
    last = c.execute("SELECT digest FROM governance_events ORDER BY sequence DESC LIMIT 1").fetchone()
    previous = last[0] if last else "0" * 64
    payload = {"resource": resource, "action": action, "details": details, **attribution()}
    checksum = digest({"previous_digest": previous, "payload": payload})
    c.execute(
        "INSERT INTO governance_events(resource,payload,previous_digest,digest) VALUES (%s,%s,%s,%s)",
        (resource, Jsonb(payload), previous, checksum),
    )
    return payload

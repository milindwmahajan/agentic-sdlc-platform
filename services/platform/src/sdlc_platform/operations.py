"""Read-only operational checks. Never return credentials or provider responses."""

import asyncio
import os
import shutil
from datetime import UTC, datetime

from .live import ledger
from .live.policy import GateError
from .repositories.context import current
from .storage import connection, runner_health
from .tickets.store import watcher

MIN_FREE_BYTES = 2 * 1024**3
WARN_FREE_BYTES = 5 * 1024**3


def disk(path="/"):
    usage = shutil.disk_usage(path)
    return {
        "total_bytes": usage.total,
        "free_bytes": usage.free,
        "status": "blocked"
        if usage.free < MIN_FREE_BYTES
        else "warning"
        if usage.free < WARN_FREE_BYTES
        else "ok",
    }


def require_disk(path="/"):
    value = disk(path)
    host_probe = os.environ.get("SDLC_HOST_DISK_PROBE")
    if host_probe and path != host_probe:
        host = disk(host_probe)
        if host["free_bytes"] < value["free_bytes"]:
            value = host
    if value["status"] == "blocked":
        raise GateError("Less than 2 GiB free disk space; free space before starting builds or verification")
    if value["status"] == "warning":
        from .live import diagnostics

        diagnostics.emit("disk_space_warning")
    return value


def database():
    with connection() as conn:
        version = conn.execute("SELECT extversion FROM pg_extension WHERE extname='vector'").fetchone()
        migration = conn.execute("SELECT max(version) FROM schema_versions").fetchone()[0]
        return {
            "status": "ok" if version and migration >= 14 else "unhealthy",
            "pgvector": version[0] if version else None,
            "schema_version": migration,
        }


async def health(temporal):
    active_repo = current.get() or {}
    plan_mode = (
        "Auto-approve clear plans (0 questions)"
        if active_repo.get("plan_approval_mode") == "auto_when_clear"
        else "Human Required"
    )
    result = {
        "api": {"status": "ok"},
        "policy": {"plan_approval": plan_mode, "merge": "Manual"},
        "checked_at": datetime.now(UTC).isoformat(),
        "disk_scope": "Docker runtime filesystem; physical host capacity is checked by scripts/doctor.py",
    }
    raw_tracing = None
    for name, check in [
        ("database", database),
        ("live_worker", runner_health),
        ("ticket_watcher", watcher),
        ("disk", disk),
        ("spending", ledger.status),
    ]:
        try:
            value = await asyncio.wait_for(asyncio.to_thread(check), 8)
            if name == "live_worker":
                raw_tracing = value.get("tracing")
                value = {
                    "status": "ok" if value.get("ready") else "unhealthy",
                    "sandbox": value.get("sandbox", "unknown"),
                    "stack_runtimes": value.get("stack_runtimes", {}),
                    "runtime_disk": value.get("runtime_disk"),
                    "host_disk": value.get("host_disk"),
                }
            if name == "ticket_watcher":
                value = {"status": "ok" if value.get("healthy") else "unhealthy"}
            result[name] = value
        except Exception:  # noqa: BLE001 -- report individual probe failures without exposing credentials
            result[name] = {"status": "unavailable"}
    try:
        healthy = await asyncio.wait_for(temporal.service_client.check_health(), 5)
        result["temporal"] = {"status": "ok" if healthy else "unhealthy"}
    except Exception:  # noqa: BLE001 -- report individual probe failures without exposing credentials
        result["temporal"] = {"status": "unavailable"}
    result["host_disk"] = result.get("live_worker", {}).pop("host_disk", None) or {"status": "unknown"}
    result["sandbox"] = {"status": result.get("live_worker", {}).get("sandbox", "unknown")}
    if isinstance(raw_tracing, dict):
        mode = raw_tracing.get("mode")
        project = raw_tracing.get("project")
        result["tracing"] = {
            "enabled": bool(raw_tracing.get("enabled")),
            "mode": mode if mode in {"scrubbed", "metadata_only", "off"} else "off",
            "project": project if isinstance(project, str) and len(project) <= 120 else None,
        }
    else:
        result["tracing"] = {"enabled": False, "mode": "off", "project": None}
    return result

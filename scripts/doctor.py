"""Local preflight, no paid calls; exits nonzero if a required check fails."""

import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import httpx
from sdlc_platform.operations import disk

ROOT = Path(__file__).resolve().parents[1]


def main():
    results = []

    def record(name, ok, detail):
        results.append({"check": name, "ok": bool(ok), "detail": detail})

    capacity = disk(str(ROOT))
    record("Host disk", capacity["status"] != "blocked", capacity)
    for file in [
        ROOT / ".secrets/live.env",
        ROOT / ".secrets/webhooks.env",
        ROOT / ".secrets/operator.env",
        ROOT / ".secrets/providers/providers.env",
    ]:
        if not file.exists():
            record(file.name, file.name != "live.env", "Not configured")
        else:
            mode = stat.S_IMODE(file.stat().st_mode)
            record(
                file.name,
                mode & 0o077 == 0 and not file.is_symlink() and file.stat().st_uid == os.getuid(),
                "Owner-only permissions required (chmod 600); contents never displayed",
            )
    commands = [
        ("Docker", ["docker", "info", "--format", "{{.ServerVersion}}"]),
        ("Compose", ["docker", "compose", "version", "--short"]),
        (
            "Compose services",
            ["docker", "compose", "-f", "compose.yaml", "-f", "compose.live.yaml", "ps", "--format", "json"],
        ),
    ]
    for name, argv in commands:
        try:
            result = subprocess.run(argv, cwd=ROOT, capture_output=True, text=True, timeout=20, check=False)
            ok = result.returncode == 0
            if name == "Compose services" and ok:
                raw = result.stdout.strip()
                rows = (
                    json.loads(raw)
                    if raw.startswith("[")
                    else [json.loads(line) for line in raw.splitlines()]
                )
                expected = {"api", "postgres", "temporal", "worker", "live-worker", "dashboard"}
                ok = expected <= {
                    row["Service"]
                    for row in rows
                    if row.get("State") == "running" and row.get("Health") == "healthy"
                }
            record(name, ok, "Verified" if ok else "Unavailable or unhealthy; inspect docker compose ps")
        except (OSError, subprocess.TimeoutExpired, ValueError, KeyError):
            record(name, False, "Check failed; inspect local Docker installation")
    try:
        response = httpx.get("http://127.0.0.1:4180/v1/operations", timeout=45)
        response.raise_for_status()
        health = response.json()
        for stack, status in health.get("live_worker", {}).get("stack_runtimes", {}).items():
            record(
                "Runtime " + stack,
                status in {"ok", "not_configured"},
                "Optional adapter not configured" if status == "not_configured" else status,
            )
        for name in ["api", "database", "temporal", "live_worker", "ticket_watcher", "sandbox"]:
            record(name, health.get(name, {}).get("status") == "ok", health.get(name, {}))
    except (httpx.HTTPError, ValueError):
        record("Deployed API", False, "http://127.0.0.1:4180 is unavailable")
    print(json.dumps(results, indent=2))
    return 0 if all(item["ok"] for item in results) else 1


if __name__ == "__main__":
    sys.exit(main())

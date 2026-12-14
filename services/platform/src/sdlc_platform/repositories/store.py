import json
import os
from pathlib import Path

from psycopg.types.json import Jsonb

from ..live.policy import GateError
from ..storage import connection
from .models import PILOT, RepositoryInput


def migrate(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS repositories (
        slug text PRIMARY KEY, revision integer NOT NULL, payload jsonb NOT NULL)""")
    legacy = json.loads(Path(os.environ.get("LIVE_PROFILE", "deploy/pilot-profile.json")).read_text())
    seed = RepositoryInput(
        slug=legacy["repository"],
        display_name="Task Tracker Pilot",
        default_branch=legacy["branch"],
        allowed_paths=["src/task_tracker/**", "tests/test_*.py", "README.md", "docs/**"],
    ).model_dump()
    seed.update(
        revision=1,
        status="ready",
        execution=legacy,
        doctor={
            "seeded": True,
            "message": "Existing operator-validated pilot preserved. Run Doctor to refresh capabilities.",
        },
    )
    # Older versions could seed a webhook destination with another repository's
    # validated execution profile. Require preflight for that destination.
    conn.execute("""UPDATE repositories SET revision=revision+1,
        payload=(payload - 'execution') || jsonb_build_object(
            'slug',slug,'revision',revision+1,'status','draft','doctor',NULL)
        WHERE slug <> payload->>'slug' AND payload->'doctor'->>'seeded'='true'""")
    conn.execute(
        "INSERT INTO repositories VALUES (%s,1,%s) ON CONFLICT DO NOTHING", (seed["slug"], Jsonb(seed))
    )
    conn.execute("""CREATE TABLE IF NOT EXISTS repository_run_slots (
        repository text PRIMARY KEY, run_id text UNIQUE NOT NULL, request_digest text NOT NULL)""")
    if not conn.execute("SELECT 1 FROM schema_versions WHERE version=9").fetchone():
        conn.execute(
            "INSERT INTO repository_run_slots SELECT %s,run_id,request_digest FROM live_run_slot ON CONFLICT DO NOTHING",
            (PILOT,),
        )
    conn.execute("""CREATE TABLE IF NOT EXISTS repository_intake_config (
        repository text PRIMARY KEY, payload jsonb NOT NULL)""")
    conn.execute("ALTER TABLE ticket_intakes ADD COLUMN IF NOT EXISTS repository_profile jsonb")
    conn.execute("INSERT INTO schema_versions VALUES (9) ON CONFLICT DO NOTHING")


def listing():
    with connection() as c:
        return [r[0] for r in c.execute("SELECT payload FROM repositories ORDER BY slug")]


def get(slug):
    with connection() as c:
        row = c.execute("SELECT payload FROM repositories WHERE slug=%s", (slug,)).fetchone()
    if not row:
        raise GateError("Repository is not onboarded")
    return row[0]


def execution(slug, ready=False):
    item = get(slug)
    if ready and item["status"] != "ready":
        raise GateError("Repository is not ready. Run Preflight Check before paid work.")
    base = (
        item.get("execution")
        if (item.get("execution") or {}).get("stack_adapter", "python-pytest-ruff")
        == item.get("stack_adapter", "python-pytest-ruff")
        else None
    ) or {
        "id": "python-pytest-ruff",
        "manifest_hashes": {},
        "baseline_tests": 1,
        "max_calls": 10,
        "max_completion_tokens": 24000,
        "max_context_bytes": 360000,
        "max_repairs": 3,
        "baseline_mode": "latest_validated",
    }
    base = {**base, **item.get("operator_limits", {})}
    stack = item.get("stack_adapter", "python-pytest-ruff")
    result = {
        **base,
        "repository": item["slug"],
        "workspace_root": item.get("workspace_root", ""),
        "stack_adapter": stack,
        "id": base["id"] if stack == "python-pytest-ruff" else stack,
        "branch": item["default_branch"],
        "registry_revision": item["revision"],
        "registry_status": item["status"],
        "allowed_paths": item["allowed_paths"],
        "protected_paths": item["protected_paths"],
        "test_command": item["test_command"],
        "lint_command": item["lint_command"],
    }
    for field in ("model_selection", "execution_call_limit", "run_budget_cents"):
        if item.get(field) is not None:
            result[field] = item[field]
    if item.get("plan_approval_mode") == "auto_when_clear":
        result["plan_approval_mode"] = "auto_when_clear"
    return result


def save(data, expected=None):
    value = RepositoryInput.model_validate(data).model_dump()
    with connection() as c:
        c.execute("SELECT pg_advisory_xact_lock(7392408)")
        row = c.execute(
            "SELECT payload FROM repositories WHERE slug=%s FOR UPDATE", (value["slug"],)
        ).fetchone()
        if (row is None) != (expected is None) or (row and row[0]["revision"] != expected):
            raise GateError("Repository changed or already exists; reload before saving")
        if row:
            prior = row[0].get("execution") or row[0].get("operator_limits", {})
            value["operator_limits"] = {
                key: prior[key]
                for key in ("max_calls", "max_completion_tokens", "max_context_bytes", "max_repairs")
                if key in prior
            }
        value.update(revision=(expected or 0) + 1, status="draft", doctor=None)
        c.execute(
            "INSERT INTO repositories VALUES (%s,%s,%s) ON CONFLICT(slug) DO UPDATE SET revision=excluded.revision,payload=excluded.payload",
            (value["slug"], value["revision"], Jsonb(value)),
        )
        from ..governance import record

        record(
            c,
            "repository:" + value["slug"],
            "onboard" if expected is None else "edit",
            {"revision": value["revision"]},
        )
    return value


def doctor_result(slug, revision, report, execution_profile=None):
    with connection() as c:
        c.execute("SELECT pg_advisory_xact_lock(7392408)")
        row = c.execute("SELECT payload FROM repositories WHERE slug=%s FOR UPDATE", (slug,)).fetchone()
        if not row or row[0]["revision"] != revision or row[0]["status"] == "disabled":
            raise GateError("Profile changed during preflight; results discarded. Run preflight again.")
        item = row[0]
        item.update(
            doctor=report, status="ready" if report["ready"] else "preflight_failed", revision=revision + 1
        )
        if execution_profile:
            item["execution"] = execution_profile
        c.execute(
            "UPDATE repositories SET revision=%s,payload=%s WHERE slug=%s",
            (item["revision"], Jsonb(item), slug),
        )
        from ..governance import record

        record(
            c,
            "repository:" + slug,
            "profile_update",
            {"revision": item["revision"], "status": item["status"]},
        )
    return item


def disable(slug, revision):
    with connection() as c:
        c.execute("SELECT pg_advisory_xact_lock(7392408)")
        row = c.execute("SELECT payload FROM repositories WHERE slug=%s FOR UPDATE", (slug,)).fetchone()
        if not row or row[0]["revision"] != revision:
            raise GateError("Repository changed; reload before disabling")
        item = {**row[0], "status": "disabled", "revision": revision + 1}
        c.execute(
            "UPDATE repositories SET revision=%s,payload=%s WHERE slug=%s",
            (item["revision"], Jsonb(item), slug),
        )
        from ..governance import record

        record(
            c,
            "repository:" + slug,
            "profile_update",
            {"revision": item["revision"], "status": item["status"]},
        )
    return item

import os
from copy import deepcopy

import pytest
from fastapi.testclient import TestClient
from sdlc_platform import api, auth
from sdlc_platform.audit import assemble
from sdlc_platform.domain import digest, new_state
from sdlc_platform.storage import connection, migrate, save_snapshot

HEADERS = {"origin": "http://127.0.0.1:4180", "x-sdlc-client": "local-demo"}


@pytest.fixture
def client(monkeypatch):
    url = os.environ.get("TICKET_TEST_DATABASE_URL")
    if not url:
        pytest.fail("Disposable PostgreSQL required for operator security tests")
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("SDLC_AUTH_MODE", "token")
    monkeypatch.setenv("SDLC_OPERATOR_TOKEN", "test-only-operator-token-long-random-value")
    monkeypatch.setenv("SDLC_OPERATOR_LABEL", "Test Operator")
    monkeypatch.setenv("SDLC_COOKIE_SECURE", "false")
    monkeypatch.delenv("SDLC_REPOSITORY_REGISTRY", raising=False)
    migrate()
    with connection() as c:
        c.execute("TRUNCATE operator_sessions,operator_login_limits,governance_events")
    return TestClient(api.app)


def sign_in(client):
    r = client.post("/v1/auth/session", headers=HEADERS, json={"token": os.environ["SDLC_OPERATOR_TOKEN"]})
    assert r.status_code == 200
    assert "HttpOnly" in r.headers["set-cookie"] and "SameSite=strict" in r.headers["set-cookie"]
    return {**HEADERS, "x-sdlc-csrf": r.json()["csrf"]}


def test_invalid_token_and_missing_configuration(client, monkeypatch):
    assert client.post("/v1/auth/session", headers=HEADERS, json={"token": "wrong"}).status_code == 401
    monkeypatch.delenv("SDLC_OPERATOR_TOKEN")
    assert client.post("/v1/auth/session", headers=HEADERS, json={"token": "anything"}).status_code == 401
    assert client.get("/v1/runs").status_code == 401


def test_session_csrf_logout_rotation_and_expiry(client, monkeypatch):
    headers = sign_in(client)
    assert client.get("/v1/auth/status").json()["actor"]["label"] == "Test Operator"
    assert client.delete("/v1/auth/session", headers=HEADERS).status_code == 403
    assert (
        client.delete("/v1/auth/session", headers={**headers, "origin": "https://evil.example"}).status_code
        == 403
    )
    assert client.delete("/v1/auth/session", headers=headers).status_code == 200
    assert client.get("/v1/runs").status_code == 401
    sign_in(client)
    monkeypatch.setenv("SDLC_OPERATOR_TOKEN", "rotated")
    assert client.get("/v1/runs").status_code == 401
    sign_in(client)
    with connection() as c:
        c.execute("UPDATE operator_sessions SET expires_at=now()-interval '1 second'")
    assert client.get("/v1/runs").status_code == 401


@pytest.mark.parametrize("provider", ["github", "linear", "jira"])
@pytest.mark.parametrize("prefix", ["/api", "/v1"])
def test_webhook_bypass_is_exact_and_still_signed(client, provider, prefix):
    assert client.post(f"{prefix}/webhooks/{provider}", json={}).status_code == 403
    assert client.get(f"{prefix}/webhooks/{provider}").status_code == 401
    assert client.post(f"{prefix}/webhooks/unknown", json={}).status_code == 401
    assert client.get("/v1/auth/status/other").status_code == 401


def test_local_origin_and_invalid_mode(client, monkeypatch):
    monkeypatch.setenv("SDLC_AUTH_MODE", "local")
    assert client.get("/v1/auth/status").json()["actor"]["label"] == "local-owner"
    assert client.post("/v1/runs", json={}).status_code == 403
    assert client.post("/v1/runs", headers=HEADERS, json={}).status_code == 422
    monkeypatch.setenv("SDLC_AUTH_MODE", "typo")
    assert client.get("/v1/runs").status_code == 503


def test_secure_cookie_default_and_rate_limit(client, monkeypatch):
    monkeypatch.delenv("SDLC_COOKIE_SECURE")
    r = client.post("/v1/auth/session", headers=HEADERS, json={"token": os.environ["SDLC_OPERATOR_TOKEN"]})
    assert "Secure" in r.headers["set-cookie"]
    with connection() as c:
        c.execute("UPDATE operator_login_limits SET attempts=20")
    assert client.post("/v1/auth/session", headers=HEADERS, json={"token": "wrong"}).status_code == 429


def test_audit_export_integrity_and_snapshot_attribution(client):
    state = new_state(
        "audit-fixture",
        {
            "title": "Audit example",
            "requirement": "Test audit evidence",
            "criteria": ["Verified"],
            "scenario": "success",
            "budget": 7,
        },
    )
    state.update(
        repository="team/repo",
        plan_approval={
            "actor": {"label": "Test Operator", "session": "audit-session"},
            "digest": "plan",
            "timestamp": "2026-12-03T12:00:00Z",
        },
    )
    save_snapshot(state)
    save_snapshot(state)
    assert client.get("/v1/runs/audit-fixture/audit-bundle").status_code == 401
    sign_in(client)
    r = client.get("/v1/runs/audit-fixture/audit-bundle")
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
    value = r.json()
    assert digest(value["bundle"]) == value["integrity"]["digest"]
    events = value["bundle"]["governance_events"]
    assert "Not recorded." in client.get("/v1/runs/audit-fixture/audit-bundle.md").text
    assert len(events) == 1 and events[0]["payload"]["actor"]["label"] == "Test Operator"
    assert (
        digest({"previous_digest": events[0]["previous_digest"], "payload": events[0]["payload"]})
        == events[0]["digest"]
    )
    state.update(
        revision=state["revision"] + 1,
        operations=[{"id": "run/1", "activity": "implement", "outcome": "unconfirmed"}],
        evidence=[
            {
                "kind": "unit_tests",
                "status": "passed",
                "criteria_results": [{"id": "AC-1", "status": "missing"}],
            }
        ],
        retry_authorization={
            "actor": {"label": "Reviewer"},
            "candidate": "abc",
            "roles": ["security_review"],
        },
    )
    save_snapshot(state)
    save_snapshot(state)
    bundle = client.get("/v1/runs/audit-fixture/audit-bundle").json()["bundle"]
    assert bundle["retry_authorization"] == state["retry_authorization"]
    assert len(bundle["governance_events"]) == 2
    assert bundle["governance_events"][-1]["payload"]["action"] == "retry_reviews"
    changed = deepcopy(value)
    changed["bundle"]["run"]["state"] = "merged"
    assert digest(changed["bundle"]) != changed["integrity"]["digest"]
    report = client.get("/v1/runs/audit-fixture/audit-bundle.md")
    assert (
        report.status_code == 200
        and "AC-1 · missing" in report.text
        and "run/1 implement · unconfirmed" in report.text
    )
    assert client.get("/v1/runs/missing-audit-run/audit-bundle").status_code == 404
    with connection() as c:
        assert os.environ["SDLC_OPERATOR_TOKEN"] not in str(
            c.execute("SELECT * FROM operator_sessions").fetchall()
        )


def test_historical_evidence_is_not_invented():
    bundle = assemble({"id": "old"}, [], [], "unknown")["bundle"]
    assert bundle["planning"]["plan_approval"] is None
    assert bundle["requirement"]["repository_profile"] is None
    assert bundle["verification"] == []


def test_repository_actor_is_transactional(client):
    headers = sign_in(client)
    with connection() as c:
        c.execute("DELETE FROM repositories WHERE slug='audit/new-repository'")
    r = client.post(
        "/v1/repositories",
        headers=headers,
        json={
            "slug": "audit/new-repository",
            "display_name": "Audit repository",
            "allowed_paths": ["src/**", "tests/**"],
        },
    )
    assert r.status_code == 201, r.text
    with connection() as c:
        event = c.execute(
            "SELECT payload FROM governance_events WHERE resource='repository:audit/new-repository'"
        ).fetchone()[0]
    assert event["actor"]["label"] == "Test Operator"
    assert auth.actor.get() is None  # request scope must not leak into the test caller


def test_backlog_approval_and_policy_actor(client):
    from sdlc_platform.backlog import store
    from sdlc_platform.backlog.models import Draft
    from sdlc_platform.storage import get_merge_policy, save_merge_policy

    token = auth.actor.set({"label": "local-owner", "session": None})
    try:
        item = store.create(
            Draft(
                title="Audit approval",
                requirement="Verify the operator attribution.",
                acceptance_criteria=["Approval records the operator."],
            ).model_dump(),
            "audit/repository",
        )
        store.change(item["id"], 1, "ready")
        approved = store.change(item["id"], 1, "approve")
        assert approved["approval"]["actor"]["label"] == "local-owner"
        edited = store.change(item["id"], 1, "edit", {**approved["draft"], "title": "Changed approval"})
        assert edited.get("approval") is None and edited["approved_revision"] is None
        with connection() as c:
            event = c.execute(
                "SELECT payload FROM governance_events WHERE resource=%s ORDER BY sequence DESC LIMIT 1",
                ("backlog:" + item["id"],),
            ).fetchone()[0]
        assert event["details"]["digest"] == edited["content_digest"]
        policy = get_merge_policy()
        save_merge_policy("manual", policy["revision"])
        with connection() as c:
            event = c.execute(
                "SELECT payload FROM governance_events WHERE resource='merge-policy'"
            ).fetchone()[0]
        assert event["actor"]["label"] == "local-owner"
    finally:
        auth.actor.reset(token)


def test_validation_never_echoes_submitted_token(client):
    secret = "do-not-echo-this-" * 100
    response = client.post("/v1/auth/session", headers=HEADERS, json={"token": secret})
    assert response.status_code == 422 and secret not in response.text


def test_export_detects_tampered_event_even_if_outer_digest_recomputed():
    import importlib.util
    from pathlib import Path

    spec = importlib.util.spec_from_file_location("audit_verifier", Path("scripts/verify_audit_bundle.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    event = {"previous_digest": "0" * 64, "payload": {"actor": "owner"}}
    event["digest"] = digest(event)
    value = assemble({"id": "fixture"}, [], [event], "now")
    assert module.verify(value)
    value["bundle"]["governance_events"][0]["payload"]["actor"] = "forged"
    value["integrity"]["digest"] = digest(value["bundle"])
    assert not module.verify(value)


def test_deployment_gate_and_finally_cleanup(monkeypatch):
    import importlib.util
    from pathlib import Path
    from types import SimpleNamespace

    spec = importlib.util.spec_from_file_location("safe_deploy", Path("scripts/deploy.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    commands = []

    def run(argv, **kwargs):
        commands.append(argv)
        if "compose" in argv:
            raise RuntimeError("build failed")
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(module.subprocess, "run", run)
    monkeypatch.setattr(module.shutil, "disk_usage", lambda path: SimpleNamespace(free=1024))
    assert module.main() == 1
    assert not any("compose" in cmd for cmd in commands)
    commands.clear()
    monkeypatch.setattr(module.shutil, "disk_usage", lambda path: SimpleNamespace(free=6 * 1024**3))
    with pytest.raises(RuntimeError, match="build failed"):
        module.main()
    assert sum("prune" in cmd for cmd in commands) == 4
    assert not any("volume" in cmd or "--volumes" in cmd or "--all" in cmd for cmd in commands)


def test_deploy_prunes_unused_cache_under_disk_pressure(monkeypatch):
    import importlib.util
    from pathlib import Path
    from types import SimpleNamespace

    spec = importlib.util.spec_from_file_location("disk_deploy", Path("scripts/deploy.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    commands = []
    monkeypatch.setattr(
        module.subprocess, "run", lambda argv, **kw: commands.append(argv) or SimpleNamespace(returncode=0)
    )
    monkeypatch.setattr(module.shutil, "disk_usage", lambda path: SimpleNamespace(free=3 * 1024**3))
    assert module.prune() == 0
    assert ["docker", "builder", "prune", "-f"] in commands
    assert all("volume" not in cmd and "--all" not in cmd for cmd in commands)


def test_deploy_postflight_disk_failure_is_not_success(monkeypatch):
    import importlib.util
    from pathlib import Path
    from types import SimpleNamespace

    spec = importlib.util.spec_from_file_location("postflight_deploy", Path("scripts/deploy.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    free = iter([6, 6, 1, 1])
    monkeypatch.setattr(module.shutil, "disk_usage", lambda path: SimpleNamespace(free=next(free) * 1024**3))
    monkeypatch.setattr(module.subprocess, "run", lambda *a, **kw: SimpleNamespace(returncode=0))
    assert module.main() == 1

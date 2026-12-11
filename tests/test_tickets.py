import hashlib
import hmac
import json
import time
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient
from sdlc_platform import api
from sdlc_platform.tickets import broker, routes, signatures, store
from sdlc_platform.tickets.models import TEMPLATE, criteria_from, readiness, ticket
from sdlc_platform.tickets.providers import PROVIDERS, adf_text

BODY = "## Requirement\nFilter the task list by status.\n\n## Acceptance Criteria\n- Return only matching tasks.\n- Reject unsupported status with HTTP 422.\n\n## Out of Scope\nNo database changes."


def make_ticket(**changes):
    t = ticket(
        "github",
        "7",
        "#7",
        "Filter task status",
        BODY,
        ["ready-for-ai"],
        "https://github.com/o/r/issues/7",
        "2026-12-03T10:00:00Z",
        "o/r",
    )
    return t.model_copy(update=changes)


@pytest.mark.parametrize(
    "body,ready",
    [
        (BODY, True),
        ("No structured requirements", False),
        ("## Requirement\nFilter the task list by status.\n## Acceptance Criteria\nTBD", False),
        (BODY.replace("- Return only matching tasks.", "- [ ] Return only matching tasks."), True),
        (TEMPLATE, False),
        (BODY.replace("## Requirement", "## Requirement Summary"), True),
    ],
)
def test_readiness(body, ready):
    assert readiness(make_ticket(body=body, acceptance_criteria=criteria_from(body)))["ready"] is ready


@pytest.mark.parametrize(
    "changes",
    [
        {"title": ""},
        {"open": False},
        {"acceptance_criteria": ["TBD"]},
        {"acceptance_criteria": ["a" * 501]},
        {"acceptance_criteria": ["valid result"] * 13},
    ],
)
def test_invalid_ticket(changes):
    assert not readiness(make_ticket(**changes))["ready"]


def test_digest_does_not_change_for_label_or_timestamp():
    a = make_ticket()
    b = ticket("github", "7", "#7", a.title, a.body, [], a.url, "2026-12-03T11:00:00Z", "o/r")
    assert a.content_digest == b.content_digest
    assert (
        a.content_digest
        != ticket(
            "github", "7", "#7", a.title, a.body + " changed", [], a.url, a.updated_at, "o/r"
        ).content_digest
    )


@pytest.mark.parametrize("provider", ["github", "linear", "jira"])
def test_signatures_fail_closed_and_raw_body(provider, monkeypatch):
    raw = b'{"x": 1}'
    headers = {"github": "x-hub-signature-256", "linear": "linear-signature", "jira": "x-hub-signature"}
    prefix = "" if provider == "linear" else "sha256="
    monkeypatch.delenv(f"TICKET_{provider.upper()}_WEBHOOK_SECRET", raising=False)
    with pytest.raises(signatures.SignatureError):
        signatures.verify(provider, raw, {})
    monkeypatch.setenv(f"TICKET_{provider.upper()}_WEBHOOK_SECRET", "test-secret")
    signed = {headers[provider]: prefix + hmac.new(b"test-secret", raw, hashlib.sha256).hexdigest()}
    signatures.verify(provider, raw, signed)
    with pytest.raises(signatures.SignatureError):
        signatures.verify(provider, b'{"x":1}', signed)


@pytest.mark.parametrize("timestamp", [None, 0, time.time() * 1000 - 120000, "bad"])
def test_linear_replay_window(timestamp):
    with pytest.raises(signatures.SignatureError):
        signatures.validate_linear_timestamp({"webhookTimestamp": timestamp})


def payload(provider):
    if provider == "github":
        return {
            "action": "labeled",
            "repository": {"full_name": "o/r"},
            "issue": {
                "number": 7,
                "title": "Filter task status",
                "body": BODY,
                "labels": [{"name": "ready-for-ai"}],
                "updated_at": "2026-12-03T10:00:00Z",
                "state": "open",
            },
        }
    if provider == "linear":
        return {
            "type": "Issue",
            "action": "update",
            "webhookTimestamp": time.time() * 1000,
            "data": {
                "id": "id7",
                "identifier": "PRO-7",
                "teamId": "team",
                "title": "Filter task status",
                "description": BODY,
                "labelIds": ["label1"],
                "updatedAt": "2026-12-03T10:00:00Z",
            },
        }
    return {
        "webhookEvent": "jira:issue_updated",
        "issue": {
            "id": "7",
            "key": "PRO-7",
            "fields": {
                "project": {"key": "PRO"},
                "summary": "Filter task status",
                "description": BODY,
                "labels": ["ready-for-ai"],
                "updated": "2026-12-03T10:00:00Z",
            },
        },
    }


@pytest.fixture
def configured(monkeypatch):
    monkeypatch.setenv("TICKET_REPOSITORY", "o/r")
    monkeypatch.setenv("TICKET_LINEAR_TEAM_ID", "team")
    monkeypatch.setenv("TICKET_LINEAR_LABEL_MAP", '{"label1":"ready-for-ai"}')
    monkeypatch.setenv("TICKET_JIRA_PROJECT_KEY", "PRO")
    monkeypatch.setenv("TICKET_JIRA_BASE_URL", "https://example.atlassian.net")
    for p in PROVIDERS:
        monkeypatch.setenv(f"TICKET_{p.upper()}_WEBHOOK_SECRET", "test-secret")


@pytest.mark.parametrize("provider", ["github", "linear", "jira"])
def test_normalization(provider, configured):
    t = PROVIDERS[provider].normalize(payload(provider), "o/r")
    assert readiness(t)["ready"] and t.labels == ["ready-for-ai"] and t.provider == provider


@pytest.mark.parametrize("marker", ["*", "#"])
def test_jira_cloud_wiki_description_passes_readiness(configured, marker):
    event = payload("jira")
    event["issue"]["fields"]["description"] = (
        f"h1. Requirement\n\nShow signed receipts.\n\nh2. Acceptance Criteria\n\n{marker} Record the issue key."
    )
    result = PROVIDERS["jira"].normalize(event, "o/r")
    assert readiness(result)["ready"]
    assert result.acceptance_criteria == ["Record the issue key."]


def test_jira_adf_headings_and_lists():
    doc = {
        "type": "doc",
        "content": [
            {"type": "heading", "content": [{"type": "text", "text": "Acceptance Criteria"}]},
            {
                "type": "bulletList",
                "content": [
                    {
                        "type": "listItem",
                        "content": [
                            {
                                "type": "paragraph",
                                "content": [{"type": "text", "text": "Return matching tasks"}],
                            }
                        ],
                    }
                ],
            },
        ],
    }
    assert criteria_from(adf_text(doc)) == ["Return matching tasks"]


@pytest.mark.parametrize("provider", ["github", "linear", "jira"])
def test_signed_webhook_bypasses_origin_but_not_auth(provider, configured, monkeypatch):
    recorded = []
    monkeypatch.setattr(store, "observe", lambda t, s, d: recorded.append((t, s, d)) or {"outcome": "queued"})
    client = TestClient(api.app)
    data = json.dumps(payload(provider)).encode()
    head = {
        "github": {"x-github-delivery": "delivery", "x-github-event": "issues"},
        "linear": {"linear-delivery": "delivery"},
        "jira": {"x-atlassian-webhook-identifier": "delivery"},
    }[provider]
    sign_header = {"github": "x-hub-signature-256", "linear": "linear-signature", "jira": "x-hub-signature"}[
        provider
    ]
    head[sign_header] = ("" if provider == "linear" else "sha256=") + hmac.new(
        b"test-secret", data, hashlib.sha256
    ).hexdigest()
    assert client.post("/api/webhooks/" + provider, content=data, headers=head).status_code == 202
    assert recorded[0][0].acceptance_criteria and recorded[0][2]["digest"] == hashlib.sha256(data).hexdigest()
    head[sign_header] = "bad"
    assert client.post("/api/webhooks/" + provider, content=data, headers=head).status_code == 403
    assert len(recorded) == 1


def test_webhook_size_bound():
    assert TestClient(api.app).post("/api/webhooks/github", content=b"a" * 262145).status_code == 413


def test_config_cas_and_local_origin(monkeypatch):
    client = TestClient(api.app)
    body = {
        "expected_revision": 0,
        "mode": "manual_only",
        "trigger_label": "ready-for-ai",
        "poll_interval": 60,
    }
    assert client.post("/v1/tickets/config", json=body).status_code == 403
    monkeypatch.setattr(store, "save_config", lambda *a: None)
    headers = {"origin": "http://127.0.0.1:4180", "x-sdlc-client": "local-demo"}
    assert client.post("/v1/tickets/config", json=body, headers=headers).status_code == 409
    body["poll_interval"] = 1
    assert client.post("/v1/tickets/config", json=body, headers=headers).status_code == 422


def test_changed_manual_selection_never_queues(monkeypatch):
    monkeypatch.setattr(broker, "github_ticket", lambda n: make_ticket())
    monkeypatch.setattr(store, "observe", lambda *a: pytest.fail("Must not queue changed selection"))
    assert "changed" in broker.operation({"action": "start", "number": 7, "content_digest": "old"})["error"]


def test_browse_empty_and_provider_error(monkeypatch):
    monkeypatch.setattr(broker, "github_issues", list)
    monkeypatch.setattr(broker, "profile", lambda: {"repository": "o/r"})
    monkeypatch.setattr(store, "list_intakes", list)
    assert broker.operation({"action": "browse"})["issues"] == []

    def fail():
        raise broker.GateError("GitHub read denied")

    monkeypatch.setattr(broker, "github_issues", fail)
    assert broker.operation({"action": "browse"})["error"] == "GitHub read denied"


def test_readonly_endpoint_uses_worker_no_model(monkeypatch):
    monkeypatch.setattr(routes, "runner_health", lambda: {"ready": True})
    api.app.state.temporal = type(
        "Client", (), {"execute_workflow": AsyncMock(return_value={"issues": []})}
    )()
    assert TestClient(api.app).get("/v1/tickets/github/issues").json() == {"issues": []}


def test_legacy_issue_start_uses_same_readiness_pipeline(monkeypatch):
    monkeypatch.setenv("SDLC_MODE", "hybrid")
    call = AsyncMock(return_value={"id": "ticket-deduplicated", "outcome": "duplicate_ticket"})
    monkeypatch.setattr(routes, "broker", call)
    headers = {
        "origin": "http://127.0.0.1:4180",
        "x-sdlc-client": "local-demo",
        "idempotency-key": "00000000-0000-0000-0000-000000000001",
    }
    result = TestClient(api.app).post(
        "/v1/live/runs",
        json={
            "title": "Filter tasks",
            "requirement": "Filter tasks by status",
            "criteria": ["A caller-supplied criterion"],
            "issue_number": 7,
        },
        headers=headers,
    )
    assert result.status_code == 202 and result.json()["id"] == "ticket-deduplicated"
    assert call.call_args.args[1] == {"action": "import_start", "number": 7}

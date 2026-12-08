import platform
from copy import deepcopy

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sdlc_platform.api import Command, Requirement, app
from sdlc_platform.domain import (
    Conflict,
    command,
    digest,
    event,
    new_state,
    reserve,
    settle,
    verification_passes,
)

STAMP = "2026-12-02T12:00:00Z"


def state():
    s = new_state(
        "sim-test",
        {
            "title": "Example",
            "requirement": "A sufficiently clear requirement",
            "criteria": ["A criterion"],
            "scenario": "success",
            "budget": 6,
        },
    )
    s["plan_digest"] = digest({"plan": "first"})
    event(s, "awaiting_plan_approval", "plan ready", STAMP)
    return s


def cmd(s, action="approve_plan", **extra):
    return {
        "command_id": "one",
        "expected_revision": s["revision"],
        "action": action,
        "plan_digest": s["plan_digest"],
        **extra,
    }


def test_standard_library_platform_not_shadowed():
    assert platform.system()
    assert "sdlc_platform" not in platform.__file__


def test_plan_approval_is_payload_bound_and_idempotent():
    s = state()
    c = cmd(s)
    first = command(s, c, STAMP)
    revision = s["revision"]
    assert command(s, c, STAMP) == first
    assert s["revision"] == revision
    with pytest.raises(Conflict, match="different payload"):
        command(s, {**c, "action": "cancel"}, STAMP)


def test_stale_revision_cannot_approve():
    s = state()
    with pytest.raises(Conflict, match="Run changed"):
        command(s, cmd(s, expected_revision=0), STAMP)
    assert s["state"] == "awaiting_plan_approval"


def test_wrong_plan_digest_rejected():
    s = state()
    with pytest.raises(Conflict, match="current plan"):
        command(s, cmd(s, plan_digest="outdated"), STAMP)


def test_requirement_revision_invalidates_evidence_and_approval():
    s = state()
    old = s["generation"]
    s["candidate"] = "old"
    s["evidence"] = [{"status": "passed"}]
    command(s, cmd(s, "revise", requirement="New requirement", criteria=["New criterion"]), STAMP)
    assert s["generation"] == old + 1
    assert s["state"] == "planning"
    assert s["plan_digest"] is s["approved_plan"] is s["candidate"] is None
    assert not s["evidence"]


def test_cancel_is_terminal_and_fences_generation():
    s = state()
    command(s, cmd(s, "cancel"), STAMP)
    assert s["generation"] == 2
    with pytest.raises(Conflict, match="closed"):
        command(s, cmd(s, command_id="two"), STAMP)


def test_reservation_prevents_parallel_overspend():
    s = state()
    assert reserve(s, "first", 4)
    assert not reserve(s, "second", 4)
    assert s["reserved"] == 4
    assert reserve(s, "first", 4)
    settle(s, "first")
    settle(s, "first")
    assert s["spent"] == 4 and s["reserved"] == 0
    assert not reserve(s, "second", 4)


def evidence(s):
    s["candidate"] = "sim-1-0"
    return [
        {
            "kind": k,
            "candidate": s["candidate"],
            "generation": s["generation"],
            "status": "passed",
            "tests": 12 if k.endswith("tests") else None,
        }
        for k in ["code_review", "security_review", "unit_tests", "regression_tests"]
    ]


@pytest.mark.parametrize(
    "failure", ["missing", "empty", "wrong_candidate", "old_generation", "failed", "duplicate"]
)
def test_verification_fails_closed(failure):
    s = state()
    s["evidence"] = evidence(s)
    assert verification_passes(s)
    if failure == "missing":
        s["evidence"].pop()
    elif failure == "empty":
        s["evidence"][2]["tests"] = 0
    elif failure == "wrong_candidate":
        s["evidence"][0]["candidate"] = "another"
    elif failure == "old_generation":
        s["evidence"][0]["generation"] = 0
    elif failure == "duplicate":
        s["evidence"].append(deepcopy(s["evidence"][0]))
    else:
        s["evidence"][0]["status"] = "failed"
    assert not verification_passes(s)


def test_cannot_acknowledge_without_complete_evidence():
    s = state()
    s["state"] = "ready_for_review"
    s["candidate"] = "sim-1-0"
    with pytest.raises(Conflict, match="incomplete"):
        command(s, cmd(s, "accept_review", candidate=s["candidate"]), STAMP)


def test_acknowledgment_does_not_merge():
    s = state()
    s["evidence"] = evidence(s)
    s["state"] = "ready_for_review"
    command(s, cmd(s, "accept_review", candidate=s["candidate"]), STAMP)
    assert s["state"] == "reviewed"
    assert "No PR or merge" in s["events"][-1]["message"]


@pytest.mark.parametrize(
    "field,value",
    [("criteria", []), ("criteria", [" "]), ("budget", 0), ("scenario", "live"), ("title", "   ")],
)
def test_invalid_requirement_rejected(field, value):
    data = {"title": "Example", "requirement": "Valid business requirement", "criteria": ["Works"]}
    data[field] = value
    with pytest.raises(ValidationError):
        Requirement(**data)


def test_revision_requires_complete_payload():
    with pytest.raises(ValidationError):
        Command(command_id="00000000-0000-0000-0000-000000000001", expected_revision=1, action="revise")


def test_cross_site_write_blocked_before_backend_access():
    client = TestClient(app)
    assert (
        client.post(
            "/v1/runs", json={}, headers={"Origin": "https://attacker.invalid", "X-SDLC-Client": "local-demo"}
        ).status_code
        == 403
    )
    assert client.post("/v1/runs", json={}).status_code == 403

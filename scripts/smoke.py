"""Exercise the running local Compose stack. Never contacts a repository or model."""

import json
import time
import urllib.error
import urllib.request
import uuid

BASE = "http://127.0.0.1:4180/v1"


def request(path, body=None, key=None, expected=200):
    data = json.dumps(body).encode() if body is not None else None
    headers = {
        "Content-Type": "application/json",
        "Origin": "http://127.0.0.1:4180",
        "X-SDLC-Client": "local-demo",
    }
    if key:
        headers["Idempotency-Key"] = key
    req = urllib.request.Request(BASE + path, data=data, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            status, result = r.status, json.load(r)
    except urllib.error.HTTPError as e:
        status, result = e.code, json.load(e)
    assert status == expected, (path, status, result)
    return result


def wait(run_id, state):
    for _ in range(80):
        r = request("/runs/" + run_id)
        if r["state"] == state:
            return r
        time.sleep(0.5)
    raise AssertionError((state, r))


def command(r, action, expected=200, **extra):
    return request(
        "/runs/" + r["id"] + "/commands",
        {"command_id": str(uuid.uuid4()), "expected_revision": r["revision"], "action": action, **extra},
        expected=expected,
    )


def start(scenario, budget=20):
    key = str(uuid.uuid4())
    body = {
        "title": "Smoke: " + scenario,
        "requirement": "Verify the deterministic control-plane fixture.",
        "criteria": ["Required evidence matches the current candidate"],
        "scenario": scenario,
        "budget": budget,
    }
    created = request("/runs", body, key, 202)
    r = wait(created["id"], "awaiting_plan_approval")
    assert request("/runs", body, key, 202)["id"] == r["id"]
    request("/runs", {**body, "title": "Different payload"}, key, 409)
    return r


if __name__ == "__main__":
    assert request("/health")["merge_enabled"] is False
    for scenario, final in [
        ("success", "ready_for_review"),
        ("repair", "ready_for_review"),
        ("blocked", "needs_attention"),
        ("empty_tests", "needs_attention"),
    ]:
        r = start(scenario)
        command(r, "approve_plan", plan_digest="stale", expected=409)
        command(r, "approve_plan", plan_digest=r["plan_digest"])
        r = wait(r["id"], final)
        if final == "ready_for_review":
            assert len(r["evidence"]) == 4
            assert r["cycle"] == (1 if scenario == "repair" else 0)
            command(r, "accept_review", candidate=r["candidate"])
            wait(r["id"], "reviewed")
        else:
            command(r, "accept_review", candidate=r["candidate"], expected=409)
            command(r, "cancel")
        print("PASS", scenario, flush=True)
    r = start("success", 1)
    command(r, "approve_plan", plan_digest=r["plan_digest"])
    r = wait(r["id"], "needs_attention")
    assert r["spent"] == 0
    command(r, "cancel")
    print("PASS budget gate", flush=True)
    r = start("success")
    old = r.copy()
    command(r, "revise", requirement="A materially revised requirement.", criteria=["New criterion"])
    r = wait(r["id"], "awaiting_plan_approval")
    assert r["generation"] == 2
    command(old, "approve_plan", plan_digest=old["plan_digest"], expected=409)
    command(r, "approve_plan", plan_digest=r["plan_digest"])
    r = wait(r["id"], "implementing")
    command(r, "cancel")
    time.sleep(3)
    assert request("/runs/" + r["id"])["state"] == "cancelled"
    print("PASS requirement invalidation and in-flight cancellation", flush=True)

"""Deterministic workflow state. Every result is explicitly simulated."""

import hashlib
import json
from copy import deepcopy


class Conflict(ValueError):
    pass


def digest(value: dict) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def new_state(run_id: str, request: dict) -> dict:
    return {
        "id": run_id,
        "title": request["title"],
        "requirement": request["requirement"],
        "criteria": request["criteria"],
        "scenario": request["scenario"],
        "budget": request["budget"],
        "spent": 0,
        "reserved": 0,
        "reservations": {},
        "revision": 0,
        "generation": 1,
        "state": "planning",
        "mode": "simulation",
        "repository": request.get("_repository", "example/task-tracker-pilot"),
        "request_digest": digest(request),
        "plan": None,
        "plan_digest": None,
        "approved_plan": None,
        "candidate": None,
        "evidence": [],
        "events": [],
        "commands": {},
        "cycle": 0,
    }


def event(s: dict, state: str, message: str, timestamp: str) -> None:
    s["state"] = state
    s["revision"] += 1
    s["events"].append(
        {
            "sequence": s["revision"],
            "state": state,
            "message": message,
            "timestamp": timestamp,
            "generation": s["generation"],
        }
    )


def public_state(s: dict) -> dict:
    return deepcopy({k: v for k, v in s.items() if k not in {"commands", "reservations"}})


def command(s: dict, cmd: dict, timestamp: str) -> dict:
    """Atomic, payload-bound command handling; caller serializes workflow access."""
    key, fingerprint = cmd["command_id"], digest(cmd)
    if key in s["commands"]:
        old = s["commands"][key]
        if old["digest"] != fingerprint:
            raise Conflict("Idempotency key was already used with a different payload")
        return old["result"]
    if len(s["commands"]) >= 100:
        raise Conflict("Simulation command limit reached; create a new run")
    if cmd["expected_revision"] != s["revision"]:
        raise Conflict("Run changed; refresh before acting")
    if s["state"] in {"cancelled", "reviewed", "expired"}:
        raise Conflict("This run is closed")
    action = cmd["action"]
    if action == "approve_plan":
        if s["state"] != "awaiting_plan_approval" or cmd.get("plan_digest") != s["plan_digest"]:
            raise Conflict("Approval does not match the current plan")
        s["approved_plan"] = s["plan_digest"]
        s["plan_approval"] = {
            "digest": s["plan_digest"],
            "actor": cmd.get("actor"),
            "timestamp": timestamp,
            "revision": s["revision"],
        }
        event(s, "queued", "Owner approved this requirement and plan version.", timestamp)
    elif action == "cancel":
        s["generation"] += 1
        event(s, "cancelled", "Owner cancelled this simulation. No external actions were taken.", timestamp)
    elif action == "revise":
        if s["generation"] >= 10:
            raise Conflict("Revision limit reached; create a new run")
        s["requirement"] = cmd["requirement"]
        s["criteria"] = cmd["criteria"]
        s["generation"] += 1
        s["plan"] = s["plan_digest"] = s["approved_plan"] = s["candidate"] = None
        s["evidence"] = []
        s["cycle"] = 0
        event(s, "planning", "Requirement revised. Previous plan and evidence invalidated.", timestamp)
    elif action == "accept_review":
        if s["state"] != "ready_for_review" or cmd.get("candidate") != s["candidate"]:
            raise Conflict("Review does not match a verified candidate")
        if not verification_passes(s):
            raise Conflict("Required verification is incomplete")
        event(
            s, "reviewed", "Owner reviewed the simulated evidence. No PR or merge was performed.", timestamp
        )
    else:
        raise Conflict("Unsupported action")
    result = {"command_id": key, "status": "applied", "revision": s["revision"], "state": s["state"]}
    s["commands"][key] = {"digest": fingerprint, "result": result}
    return result


def reserve(s: dict, operation: str, units: int) -> bool:
    if operation in s["reservations"]:
        return True
    if s["spent"] + s["reserved"] + units > s["budget"]:
        return False
    s["reservations"][operation] = {"units": units, "settled": False}
    s["reserved"] += units
    return True


def settle(s: dict, operation: str) -> None:
    reservation = s["reservations"][operation]
    if not reservation["settled"]:
        s["reserved"] -= reservation["units"]
        s["spent"] += reservation["units"]
        reservation["settled"] = True


def verification_passes(s: dict) -> bool:
    expected = {"code_review", "security_review", "unit_tests", "regression_tests"}
    if {e["kind"] for e in s["evidence"]} != expected or len(s["evidence"]) != len(expected):
        return False
    return all(
        e["status"] == "passed"
        and e["candidate"] == s["candidate"]
        and e["generation"] == s["generation"]
        and (e["kind"] not in {"unit_tests", "regression_tests"} or e["tests"] > 0)
        for e in s["evidence"]
    )

import asyncio
from copy import deepcopy
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from pydantic import ValidationError
from sdlc_platform.api import Command
from sdlc_platform.domain import new_state
from sdlc_platform.live import activities
from sdlc_platform.live.policy import mapped_plan
from sdlc_platform.live.workflow import LiveWorkflow, StopRun

RAW_PLAN = {
    "steps": ["Implement validated input"],
    "risks": [],
    "decisions": [],
    "questions": [],
    "acceptance_tests": [{"criterion_id": "AC-1", "tests": ["Reject invalid input"]}],
}


def setup_workflow(monkeypatch, questions=False):
    w = LiveWorkflow()
    w.s = new_state(
        "test-discussion",
        {
            "title": "Example",
            "requirement": "Reject invalid input",
            "criteria": ["Reject invalid input"],
            "scenario": "live",
            "budget": 7,
        },
    )
    w.s.update(
        discussion_enabled=True,
        discussion=[],
        discussion_spent=0,
        discussion_budget=3,
        plan_versions=[],
        model_usage=[],
        spent=1,
    )
    context = {
        "requirement": w.s["requirement"],
        "criteria": w.s["criteria"],
        "plan": mapped_plan(deepcopy(RAW_PLAN), w.s["criteria"]),
        "base": {"sha": "base"},
    }
    if questions:
        context["plan"]["questions"] = ["Which behavior is required?"]
    monkeypatch.setattr("sdlc_platform.live.workflow.workflow.now", lambda: datetime.now(UTC))

    async def persist():
        pass

    w.persist = persist
    w.set_plan(context)
    w.s["state"] = "awaiting_plan_approval"
    return w, context


def cmd(w, action="discuss_plan", **extra):
    return {
        "command_id": str(uuid4()),
        "expected_revision": w.s["revision"],
        "action": action,
        "plan_digest": w.s["plan_digest"],
        "message": "Explain boundary tests",
        **extra,
    }


def test_discussion_is_atomic_deduplicated_and_prevents_approval(monkeypatch):
    async def check():
        w, _ = setup_workflow(monkeypatch)
        command = cmd(w)
        first = await w.act(command)
        assert first["status"] == "applied"
        assert await w.act(command) == first
        assert len(w.s["discussion"]) == 1
        assert w.s["approved_plan"] is None
        assert (await w.act(cmd(w, "approve_plan")))["status"] == "rejected"
        assert (await w.act(cmd(w)))["status"] == "rejected"
        assert (await w.act({**command, "message": "Different"}))["status"] == "rejected"

    asyncio.run(check())


@pytest.mark.parametrize("case", ["stale_revision", "stale_plan", "blank", "oversize", "limit", "legacy"])
def test_invalid_discussion_does_not_schedule_work(monkeypatch, case):
    async def check():
        w, _ = setup_workflow(monkeypatch)
        command = cmd(w)
        if case == "stale_revision":
            command["expected_revision"] -= 1
        if case == "stale_plan":
            command["plan_digest"] = "obsolete"
        if case == "blank":
            command["message"] = " "
        if case == "oversize":
            command["message"] = "a" * 2001
        if case == "limit":
            w.s["discussion_spent"] = 3
        if case == "legacy":
            w.s["discussion_enabled"] = False
        assert (await w.act(command))["status"] == "rejected"
        assert not w.s["discussion"]
        assert w.pending_discussion is None

    asyncio.run(check())


def test_blocking_question_requires_answer_and_fresh_approval(monkeypatch):
    async def check():
        w, context = setup_workflow(monkeypatch, questions=True)
        old_digest = w.s["plan_digest"]
        assert (await w.act(cmd(w, "approve_plan")))["status"] == "rejected"
        calls = []

        async def wait(predicate, **kwargs):
            if not calls:
                await w.act(cmd(w, message="Reject invalid input without mutation"))
            else:
                assert not w.s["questions"]
                assert w.s["plan_digest"] != old_digest
                assert (await w.act(cmd(w, "approve_plan", plan_digest=old_digest)))["status"] == "rejected"
                assert (await w.act(cmd(w, "approve_plan")))["status"] == "applied"
            assert predicate()

        async def operation(name, value):
            calls.append(name)
            assert w.s["discussion_spent"] == 1
            assert w.s["approved_plan"] is None
            return {
                "plan": mapped_plan(deepcopy(RAW_PLAN), context["criteria"]),
                "answer": "Invalid input leaves state unchanged.",
                "change_summary": "Clarified rejection behavior.",
            }

        w.operation = operation
        monkeypatch.setattr("sdlc_platform.live.workflow.workflow.wait_condition", wait)
        await w.discuss_until_approved(context)
        assert calls == ["live_discuss_plan"]
        assert w.s["spent"] == 1  # Separate from execution and repair allowance.
        assert w.s["generation"] == 2
        assert w.s["approved_plan"] == w.s["plan_digest"]
        assert [m["role"] for m in context["discussion"]] == ["owner", "planner"]

    asyncio.run(check())


@pytest.mark.parametrize("outcome", ["cancel", "timeout", "invalid_response"])
def test_discussion_cannot_start_implementation_on_failure(monkeypatch, outcome):
    async def check():
        w, context = setup_workflow(monkeypatch)

        async def wait(predicate, **kwargs):
            if outcome == "timeout":
                raise TimeoutError
            await w.act(cmd(w, "cancel" if outcome == "cancel" else "discuss_plan"))

        async def operation(name, value):
            return {"error": "Invalid response"}

        w.operation = operation
        monkeypatch.setattr("sdlc_platform.live.workflow.workflow.wait_condition", wait)
        with pytest.raises(InterruptedError if outcome == "cancel" else StopRun):
            await w.discuss_until_approved(context)
        assert not w.s["approved_plan"]
        assert w.s["spent"] == 1
        assert (
            w.s["state"]
            == {"cancel": "cancelling", "timeout": "expired", "invalid_response": "needs_attention"}[outcome]
        )

    asyncio.run(check())


def test_discussion_validates_full_plan_and_retains_usage(monkeypatch):
    value = {
        "answer": "Boundary tests protect input",
        "change_summary": "No changes",
        "plan": deepcopy(RAW_PLAN),
    }

    class Model:
        def complete(self, role, instructions, context):
            assert role == "planner"
            assert context["owner_message"] == "Explain tests"
            assert "cannot override criteria" in instructions
            return value, {"total_tokens": 42}

    monkeypatch.setattr(activities, "Model", Model)
    monkeypatch.setattr(activities, "model_context", lambda context: {})
    request = {"context": {"criteria": ["Reject invalid input"]}, "message": "Explain tests"}
    result = activities.live_discuss_plan.__wrapped__(request)
    assert result["answer"] == value["answer"]
    value["plan"]["acceptance_tests"][0]["criterion_id"] = "AC-2"
    result = activities.live_discuss_plan.__wrapped__(request)
    assert result["error"]
    assert result["usage"] == {"total_tokens": 42}


@pytest.mark.parametrize("message", [None, "", "   ", "x" * 2001])
def test_api_rejects_empty_or_oversized_messages(message):
    with pytest.raises(ValidationError):
        Command(command_id=uuid4(), expected_revision=1, action="discuss_plan", message=message)


def test_full_workflow_uses_discussed_plan_only_after_fresh_approval(monkeypatch):
    """Exercise the real controller with fixture activities; no model or GitHub calls."""
    from types import SimpleNamespace

    async def check():
        w, context = setup_workflow(monkeypatch)
        context.update(
            files={},
            issue=None,
            baseline=[],
            profile={"id": "test"},
            image="test",
            model_config={"roles": {}},
        )
        calls = []
        decisions = 0
        monkeypatch.setattr("sdlc_platform.live.workflow.workflow.patched", lambda _: True)
        monkeypatch.setattr(
            "sdlc_platform.live.workflow.workflow.info", lambda: SimpleNamespace(workflow_id="fixture")
        )
        monkeypatch.setattr("sdlc_platform.live.workflow.workflow.all_handlers_finished", lambda: True)

        async def wait(predicate, **kwargs):
            nonlocal decisions
            if predicate():
                return
            if decisions == 0:
                assert (await w.act(cmd(w, message="Make the boundary test explicit")))["status"] == "applied"
            else:
                assert w.s["generation"] == 2
                assert (await w.act(cmd(w, "approve_plan")))["status"] == "applied"
            decisions += 1
            assert predicate()

        async def activity(name, value, **kwargs):
            calls.append(name)
            if name == "live_prepare":
                return {"context": context}
            if name == "live_discuss_plan":
                changed = deepcopy(context["plan"])
                changed["steps"] = ["Add explicit boundary coverage"]
                return {"plan": changed, "answer": "Added", "change_summary": "Explicit boundary coverage"}
            if name == "live_implement":
                assert value["plan"]["steps"] == ["Add explicit boundary coverage"]
                assert value["discussion"][0]["message"] == "Make the boundary test explicit"
                assert w.s["approved_plan"] == w.s["plan_digest"]
                return {"files": {}}
            if name == "live_preflight":
                return {"files": {}, "issues": []}
            if name == "live_test_author":
                return {"files": {}}
            if name == "live_seal":
                return {"candidate": "fixture-candidate"}
            if name == "live_tests":
                return {
                    "evidence": [
                        {"kind": kind, "status": "passed", "tests": 1, "candidate": value["candidate"]}
                        for kind in ["lint", "unit_tests", "regression_tests"]
                    ]
                }
            if name == "live_review":
                return {
                    "evidence": {
                        "kind": value["kind"],
                        "status": "passed",
                        "findings": [],
                        "candidate": value["candidate"],
                    }
                }
            if name == "live_publish":
                assert value["plan_digest"] == w.s["approved_plan"]
                return {"number": 0, "url": "fixture-only"}
            raise AssertionError(name)

        monkeypatch.setattr("sdlc_platform.live.workflow.workflow.wait_condition", wait)
        monkeypatch.setattr("sdlc_platform.live.workflow.workflow.execute_activity", activity)
        result = await w.run(
            {"title": "Example", "requirement": context["requirement"], "criteria": context["criteria"]}
        )
        assert result["state"] == "pr_opened"
        assert result["spent"] == 5
        assert result["discussion_spent"] == 1
        assert result["reserved"] == 0
        assert calls.index("live_discuss_plan") < calls.index("live_implement")
        assert len(result["plan_versions"]) == 2

    asyncio.run(check())

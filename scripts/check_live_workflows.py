"""Actual Temporal orchestration with explicitly FAKE model/GitHub/sandbox activities.

Validates orchestration, not live providers. Does not publish a real PR or spend tokens.
"""

import asyncio
import os
from copy import deepcopy
from uuid import uuid4

from sdlc_platform.live.workflow import LiveWorkflow
from temporalio import activity
from temporalio.exceptions import ApplicationError
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Worker

CALLS = []
CANDIDATE = "a" * 40


@activity.defn(name="persist")
async def persist(snapshot: dict):
    pass


@activity.defn(name="live_prepare")
async def prepare(request: dict):
    return {
        "context": {
            **(
                {"merge_policy": {"mode": "automatic", "revision": 1}}
                if request["requirement"].startswith("auto ")
                else {}
            ),
            **({"recovery": request["_recovery"]} if request.get("_recovery") else {}),
            "base": {"sha": "base", "tree": "tree"},
            "files": {},
            "requirement": request["requirement"],
            "criteria": request["criteria"],
            "issue": None,
            "baseline": [],
            "image": "test-image",
            "model_config": {"roles": {}, "prompt_version": "fixture"},
            "profile": {
                "id": "test-policy",
                "max_calls": 7 if request["requirement"] == "protected reviews" else 10,
            },
            "plan": {
                "steps": ["Implement feature"],
                "risks": [],
                "questions": ["Contradictory access requirements; no safe default"]
                if request["requirement"] == "blocking ambiguity"
                else [],
                "decisions": ["Use framework error conventions"],
                "acceptance_tests": ["Check expected behavior"],
            },
        },
        "usage": {"role": "planner"},
        **({"error": "Invalid criterion mapping"} if request["requirement"] == "invalid plan" else {}),
    }


@activity.defn(name="live_discuss_plan")
async def discuss(request: dict):
    CALLS.append((request["context"]["requirement"], "discuss"))
    return {
        "plan": {**request["context"]["plan"], "questions": [], "steps": ["Implement clarified feature"]},
        "answer": "Clarification recorded",
        "change_summary": "Resolved blocking question",
        "usage": {"role": "planner"},
    }


@activity.defn(name="live_implement")
async def implement(context: dict):
    CALLS.append((context["requirement"], "implement"))
    if context["requirement"] == "local block":
        raise ApplicationError("Cannot fit the request", type="StudioLocalModelBlockV1", non_retryable=True)
    if context["requirement"] == "changed requirement":
        raise ApplicationError("Ticket changed", non_retryable=True)
    await asyncio.sleep(0.5)
    if (
        context["requirement"] in {"schema correction", "protected reviews"}
        and "implementation_correction" not in context
    ):
        return {
            "error": "Invalid implementation",
            "schema_feedback": "files (missing)",
            "usage": {"role": "implementer"},
        }
    if context["requirement"] == "invalid implementation":
        return {"error": "Invalid implementation", "usage": {"role": "implementer"}}
    files = {"src/app.py": "initial"} if context["requirement"] == "stalled lint repair" else {}
    return {"files": files, "usage": {"role": "implementer"}}


@activity.defn(name="live_preflight")
async def preflight(request):
    requirement = request["context"]["requirement"]
    CALLS.append((requirement, "preflight"))
    bad = requirement in {"unrepairable", "protected reviews"} or (
        requirement in {"repairable", "test lint repair"} and not request["files"].get("fixed")
    )
    if (
        requirement == "test lint repair"
        and "tests/test_acceptance.py" in request["files"]
        and not request["files"].get("test_fixed")
    ):
        return {
            "files": request["files"],
            "issues": [{"code": "F841", "path": "tests/test_acceptance.py", "line": 1}],
        }
    if requirement == "stalled lint repair":
        return {
            "files": request["files"],
            "issues": [{"code": "F821", "path": "src/app.py", "line": 1, "column": 1}],
        }
    return {"files": request["files"], "issues": [{"code": "invalid-syntax", "line": 153}] if bad else []}


@activity.defn(name="live_repair")
async def repair(request):
    CALLS.append((request["context"]["requirement"], "repair"))
    requirement = request["context"]["requirement"]
    if requirement == "acceptance repair":
        assert request["protected_tests"] == ["tests/test_acceptance.py"]
    files = request["files"] if requirement == "stalled test repair" else {**request["files"], "fixed": "yes"}
    return {"files": files, "usage": {"role": "implementer"}}


@activity.defn(name="live_test_repair")
async def test_repair(request):
    CALLS.append((request["context"]["requirement"], "test_repair"))
    assert request["protected_tests"] == ["tests/test_acceptance.py"]
    assert all(f["path"] in request["protected_tests"] for f in request["failures"])
    return {"files": {**request["files"], "test_fixed": "yes"}, "usage": {"role": "test_author"}}


@activity.defn(name="live_test_author")
async def test_author(request: dict):
    CALLS.append((request["context"]["requirement"], "test_author"))
    if request["context"]["requirement"] == "invalid test output":
        return {"error": "Test-agent response schema rejected: too_short", "usage": {"role": "tester"}}
    files = request["files"]
    if request["context"]["requirement"] in {"acceptance repair", "test lint repair"}:
        files = {**files, "tests/test_acceptance.py": "immutable"}
    return {"files": files, "usage": {"role": "tester"}}


@activity.defn(name="live_seal")
async def seal(request: dict):
    return {"candidate": CANDIDATE}


@activity.defn(name="live_tests")
async def tests(request: dict):
    requirement = request["context"]["requirement"]
    focus = request.get("repair_focus")
    CALLS.append((requirement, focus or "full_tests"))
    bad = (
        requirement == "acceptance repair"
        and "tests/test_acceptance.py" in request["files"]
        and not request["files"].get("fixed")
    )
    test_failure = requirement in {"stalled test repair", "progressing test repair"} and not request[
        "files"
    ].get("fixed")
    kinds = (focus,) if focus else ("unit_tests", "regression_tests", "lint")
    results = []
    for kind in kinds:
        failed = bad or (test_failure and kind == "unit_tests")
        item = {"kind": kind, "status": "failed" if failed else "passed", "tests": 4, "candidate": CANDIDATE}
        if failed and kind == "unit_tests":
            item["summary"] = "FAILED tests/test_api.py::test_get - status mismatch"
        results.append(item)
    return {"evidence": results, "focused": bool(focus)}


@activity.defn(name="live_review")
async def review(request: dict):
    key = (request["context"]["requirement"], request["kind"])
    if key[0] == "review retry":
        CALLS.append(key)
    if key == ("review retry", "security_review") and CALLS.count(key) == 1:
        return {
            "evidence": {"kind": request["kind"], "status": "inconclusive", "candidate": CANDIDATE},
            "usage": {"role": request["kind"]},
        }
    blocked = request["context"]["requirement"] == "blocked review" and request["kind"] == "security_review"
    await asyncio.sleep(0.1)
    if request["context"]["requirement"] == "review outage" and request["kind"] == "security_review":
        raise ApplicationError("Provider unavailable", non_retryable=True)
    return {
        "evidence": {
            "kind": request["kind"],
            "candidate": CANDIDATE,
            "status": "failed" if blocked else "passed",
            "tests": None,
        },
        "usage": {"role": request["kind"]},
    }


@activity.defn(name="live_publish")
async def publish(request: dict):
    CALLS.append((request["context"]["requirement"], "publish"))
    return {"number": 123, "url": "https://example.invalid/fixture-pr", "candidate": CANDIDATE}


async def wait(handle, state):
    for _ in range(200):
        snapshot = await handle.query("snapshot")
        if snapshot.get("state") == state:
            return snapshot
        await asyncio.sleep(0.05)
    raise AssertionError((state, snapshot))


async def act(handle, snapshot, action="approve_plan", **extra):
    cmd = {
        "command_id": str(uuid4()),
        "expected_revision": snapshot["revision"],
        "action": action,
        "plan_digest": snapshot["plan_digest"],
        **extra,
    }
    return await handle.execute_update("act", cmd)


async def start(client, requirement, **extra):
    handle = await client.start_workflow(
        LiveWorkflow.run,
        {
            "title": "Fixture run",
            "requirement": requirement,
            "criteria": ["Behavior verified"],
            "issue_number": None,
            **extra,
        },
        id="live-" + str(uuid4()),
        task_queue="live-workflow-test",
    )
    return handle, await wait(handle, "awaiting_plan_approval")


@activity.defn(name="live_merge_check")
async def merge_check(request):
    req = request["context"]["requirement"]
    CALLS.append((req, "merge_check"))
    if req == "auto blocked":
        raise ApplicationError("Merge policy revoked", non_retryable=True)
    if req in {"auto manual", "auto cancel", "auto restart"}:
        return {"status": "waiting", "reason": "Waiting for CI"}
    return {"status": "eligible"}


@activity.defn(name="live_merge_execute")
async def merge_execute(request):
    req = request["context"]["requirement"]
    CALLS.append((req, "merge_execute"))
    if req == "auto ambiguous":
        raise ApplicationError("Merge outcome unconfirmed", non_retryable=True)
    return {"status": "merged", "sha": "merge-commit", "candidate": request["candidate"]}


async def main():
    async with await WorkflowEnvironment.start_local(
        ui=False, dev_server_existing_path=os.environ.get("TEMPORAL_CLI")
    ) as env:

        def worker():
            return Worker(
                env.client,
                task_queue="live-workflow-test",
                workflows=[LiveWorkflow],
                activities=[
                    persist,
                    prepare,
                    discuss,
                    implement,
                    preflight,
                    repair,
                    test_author,
                    test_repair,
                    seal,
                    tests,
                    review,
                    publish,
                    merge_check,
                    merge_execute,
                ],
            )

        async with worker():
            handle, snapshot = await start(env.client, "successful requirement")
            assert "Decision: Use framework error conventions" in snapshot["plan"]
            assert not CALLS
            bad = await act(handle, snapshot, plan_digest="wrong")
            assert bad["status"] == "rejected" and not CALLS
            cmd = {
                "command_id": str(uuid4()),
                "expected_revision": snapshot["revision"],
                "action": "approve_plan",
                "plan_digest": snapshot["plan_digest"],
                "actor": {"label": "workflow-test-operator", "session": "fixture-session"},
            }
            first = await handle.execute_update("act", cmd)
            assert await handle.execute_update("act", deepcopy(cmd)) == first
            result = await handle.result()
            assert result["state"] == "pr_opened" and result["spent"] == 5 and result["reserved"] == 0
            assert result["plan_approval"]["actor"]["label"] == "workflow-test-operator"
            assert result["plan_approval"]["digest"] == result["approved_plan"]
            assert len(result["evidence"]) == 5 and len(result["model_usage"]) == 5
            print(
                "PASS live orchestration: approval binding, deduplication, independent checks, bounded calls",
                flush=True,
            )

            retry, snapshot = await start(env.client, "review retry")
            await act(retry, snapshot)
            paused = await wait(retry, "awaiting_review_retry")
            assert paused["spent"] == 5 and paused["pending_reviews"] == ["security_review"]
            assert ("review retry", "publish") not in CALLS
            wrong = await act(retry, paused, "retry_reviews", candidate="other", confirmed=True)
            assert wrong["status"] == "rejected"
            await act(retry, paused, "retry_reviews", candidate=CANDIDATE, confirmed=True)
            final = await retry.result()
            assert final["state"] == "pr_opened" and final["spent"] == 6 and not final["reserved"]
            assert len(final["model_usage"]) == 6 and len(final["prior_reviews"]) == 1
            assert CALLS.count(("review retry", "security_review")) == 2
            assert CALLS.count(("review retry", "code_review")) == 1
            assert CALLS.count(("review retry", "implement")) == 1
            print("PASS confirmed retry only reruns the inconclusive review", flush=True)

            for requirement in ["blocked review", "changed requirement"]:
                handle, snapshot = await start(env.client, requirement)
                await act(handle, snapshot)
                final = await handle.result()
                assert final["state"] == "needs_attention" and final["pr"] is None
                assert (requirement, "publish") not in CALLS
            print("PASS review failure and stale ticket prevent publication", flush=True)

            corrected, snapshot = await start(env.client, "schema correction")
            await act(corrected, snapshot)
            final = await corrected.result()
            assert final["state"] == "pr_opened" and final["spent"] == 6 and final["reserved"] == 0
            assert CALLS.count(("schema correction", "implement")) == 2
            assert len(final["model_usage"]) == 6
            print("PASS one schema correction charged with full verification", flush=True)

            limited, snapshot = await start(env.client, "protected reviews")
            await act(limited, snapshot)
            final = await limited.result()
            assert final["state"] == "needs_attention" and final["stop_code"] == "verification_budget"
            assert final["spent"] == 4 and final["reserved"] == 0
            assert CALLS.count(("protected reviews", "repair")) == 1
            assert ("protected reviews", "publish") not in CALLS
            print("PASS seven-call cap protects mandatory verification after schema correction", flush=True)

            blocked, snapshot = await start(env.client, "local block")
            await act(blocked, snapshot)
            final = await blocked.result()
            assert final["state"] == "needs_attention" and final["spent"] == 1 and not final["reserved"]
            assert final["operations"][-1]["outcome"] == "blocked_locally"
            assert final["stop_code"] == "local_model_block"
            print("PASS typed pre-dispatch failure releases just its own reservation", flush=True)

            failed_impl, snapshot = await start(env.client, "invalid implementation")
            await act(failed_impl, snapshot)
            final = await failed_impl.result()
            assert final["state"] == "needs_attention" and final["spent"] == 2 and final["reserved"] == 0
            assert ("invalid implementation", "preflight") not in CALLS
            failed_review, snapshot = await start(env.client, "review outage")
            await act(failed_review, snapshot)
            final = await failed_review.result()
            assert final["state"] == "needs_attention" and final["pr"] is None
            assert {e["kind"] for e in final["evidence"]} == {
                "lint",
                "unit_tests",
                "regression_tests",
                "code_review",
            }
            assert final["spent"] == 4 and final["reserved"] == 1
            assert ("review outage", "publish") not in CALLS
            print(
                "PASS invalid implementation usage and completed sibling review evidence retained", flush=True
            )

            handle, snapshot = await start(env.client, "cancel while implementing")
            await act(handle, snapshot)
            current = await wait(handle, "implementing")
            assert (await act(handle, current, action="cancel"))["status"] == "applied"
            final = await handle.result()
            assert final["state"] == "cancelled"
            assert ("cancel while implementing", "test_author") not in CALLS
            assert ("cancel while implementing", "publish") not in CALLS
            print("PASS cancellation fences subsequent activities and PR publication", flush=True)

            rejected = await env.client.start_workflow(
                LiveWorkflow.run,
                {
                    "title": "Invalid plan fixture",
                    "requirement": "invalid plan",
                    "criteria": ["Expected"],
                    "issue_number": None,
                },
                id="live-" + str(uuid4()),
                task_queue="live-workflow-test",
            )
            final = await rejected.result()
            assert final["state"] == "needs_attention" and final["spent"] == 1 and final["reserved"] == 0
            assert len(final["model_usage"]) == 1 and final["base"] == "base"
            assert ("invalid plan", "implement") not in CALLS
            print(
                "PASS rejected planner output records completed usage and blocks implementation", flush=True
            )

            blocked = await env.client.start_workflow(
                LiveWorkflow.run,
                {
                    "title": "Blocking question",
                    "requirement": "blocking ambiguity",
                    "criteria": ["Expected"],
                    "issue_number": None,
                },
                id="live-" + str(uuid4()),
                task_queue="live-workflow-test",
            )
            pending = await wait(blocked, "awaiting_plan_approval")
            assert pending["questions"]
            assert (await act(blocked, pending))["status"] == "rejected"
            assert ("blocking ambiguity", "implement") not in CALLS
            assert (
                await act(blocked, pending, action="discuss_plan", message="Use the stated owner policy")
            )["status"] == "applied"
            clarified = await wait(blocked, "awaiting_plan_approval")
            assert not clarified["questions"] and clarified["generation"] == 2
            assert clarified["discussion_spent"] == 1 and clarified["spent"] == 1
            assert (await act(blocked, clarified, plan_digest=pending["plan_digest"]))["status"] == "rejected"
            await act(blocked, clarified)
            final = await blocked.result()
            assert final["state"] == "pr_opened" and final["spent"] == 5
            print(
                "PASS blocking questions, discussion and stale-plan rejection before fresh approval",
                flush=True,
            )

            invalid_tests, snapshot = await start(env.client, "invalid test output")
            await act(invalid_tests, snapshot)
            final = await invalid_tests.result()
            assert final["state"] == "needs_attention" and final["pr"] is None
            assert final["spent"] == 3 and final["reserved"] == 0
            assert len(final["model_usage"]) == 3 and final["candidate"] is None
            assert ("invalid test output", "publish") not in CALLS
            print("PASS invalid test output records usage and prevents publication", flush=True)

            recovered, snap = await start(
                env.client,
                "conflict recovery",
                _recovery={
                    "parent_id": "live-old",
                    "branch": "codex/live-old",
                    "head": "old-head",
                    "base": "base",
                    "approved_plan": ["Old approved plan"],
                },
                evidence=[{"kind": "security_review", "candidate": "old-head", "status": "passed"}],
                approved_plan="old-approval",
            )
            assert snap["evidence"] == [] and snap["approved_plan"] is None
            assert snap["recovery_of"] == "live-old" and snap["candidate"] is None
            refused = await act(recovered, snap, plan_digest="old-approval")
            assert refused["status"] == "rejected"
            assert ("conflict recovery", "implement") not in CALLS
            await act(recovered, snap)
            recovered_result = await recovered.result()
            assert recovered_result["state"] == "pr_opened"
            assert len(recovered_result["evidence"]) == 5
            assert all(e["candidate"] == CANDIDATE for e in recovered_result["evidence"])
            assert ("conflict recovery", "merge_execute") not in CALLS
            assert CALLS.count(("conflict recovery", "publish")) == 1
            print(
                "PASS conflict recovery invalidates old evidence and approvals, reruns all checks, and preserves manual merge",
                flush=True,
            )

            repaired_run, snapshot = await start(env.client, "repairable")
            await act(repaired_run, snapshot)
            final = await repaired_run.result()
            assert final["state"] == "pr_opened" and final["spent"] == 6 and final["cycle"] == 1
            stages = [stage for req, stage in CALLS if req == "repairable"]
            assert stages.index("repair") < stages.index("test_author")
            assert stages.count("preflight") == 3
            repaired_tests, snapshot = await start(env.client, "acceptance repair")
            await act(repaired_tests, snapshot)
            final = await repaired_tests.result()
            assert final["state"] == "pr_opened" and final["spent"] == 6 and final["cycle"] == 1
            stages = [stage for req, stage in CALLS if req == "acceptance repair"]
            assert stages.index("test_author") < stages.index("repair")
            print(
                "PASS acceptance failure repairs implementation with independent tests protected", flush=True
            )
            exhausted, snapshot = await start(env.client, "unrepairable")
            await act(exhausted, snapshot)
            final = await exhausted.result()
            assert final["state"] == "needs_attention" and final["spent"] == 5 and final["cycle"] == 3
            assert ("unrepairable", "test_author") not in CALLS
            assert ("unrepairable", "publish") not in CALLS
            print(
                "PASS early repair rechecks before tester; three repairs exhaust v2 repair allowance",
                flush=True,
            )

            for requirement in ("stalled lint repair", "stalled test repair", "progressing test repair"):
                handle, snapshot = await start(env.client, requirement)
                await act(handle, snapshot)
                final = await handle.result()
                stages = [stage for req, stage in CALLS if req == requirement]
                assert stages.count("repair") == 1
                if requirement == "progressing test repair":
                    assert final["state"] == "pr_opened" and final["spent"] == 6
                    focused = stages.index("unit_tests")
                    assert stages[focused + 1] == "full_tests"
                    assert stages[-2:] == ["full_tests", "publish"]
                else:
                    assert final["state"] == "needs_attention" and final["spent"] == 3 and final["pr"] is None
                    assert "unchanged inputs" in final["events"][-1]["message"]
                    assert final["verification_failures"]
                    assert "publish" not in stages
                    if requirement == "stalled test repair":
                        assert stages.count("full_tests") == 1
                        assert stages[-1] == "unit_tests"
            print(
                "PASS repeated lint and test failures stop after one repair; a passing focused check reruns all checks",
                flush=True,
            )

            routed, snapshot = await start(env.client, "test lint repair")
            await act(routed, snapshot)
            final = await routed.result()
            assert final["state"] == "pr_opened" and final["spent"] == 7 and final["cycle"] == 2
            stages = [stage for req, stage in CALLS if req == "test lint repair"]
            assert stages.count("repair") == 1 and stages.count("test_repair") == 1
            assert stages.index("test_author") < stages.index("test_repair") < stages.index("publish")
            print(
                "PASS acceptance lint routes to test author and shares seven-call/two-repair budget",
                flush=True,
            )

            for requirement, expected in [
                ("auto success", "merged"),
                ("auto blocked", "needs_attention"),
                ("auto ambiguous", "merge_unconfirmed"),
            ]:
                auto, snap = await start(env.client, requirement)
                assert snap["merge_policy"]["mode"] == "automatic"
                await act(auto, snap)
                result = await auto.result()
                assert result["state"] == expected, result
                assert CALLS.count((requirement, "merge_execute")) == (
                    0 if requirement == "auto blocked" else 1
                )
            for requirement, action, expected in [
                ("auto manual", "require_manual_merge", "pr_opened"),
                ("auto cancel", "cancel", "cancelled"),
            ]:
                auto, snap = await start(env.client, requirement)
                await act(auto, snap)
                snap = await wait(auto, "awaiting_checks")
                await act(auto, snap, action=action)
                result = await auto.result()
                assert result["state"] == expected, result
                assert (requirement, "merge_execute") not in CALLS
            print(
                "PASS automatic merge, revocation, ambiguous outcome, manual override and cancellation",
                flush=True,
            )
            merge_restart, snap = await start(env.client, "auto restart")
            await act(merge_restart, snap)
            await wait(merge_restart, "awaiting_checks")

            restart, snapshot = await start(env.client, "restart recovery")
            await act(restart, snapshot, action="discuss_plan", message="Clarify the approach")
            snapshot = await wait(restart, "awaiting_plan_approval")
            assert snapshot["generation"] == 2
        async with worker():
            merge_snapshot = await wait(merge_restart, "awaiting_checks")
            await act(merge_restart, merge_snapshot, action="require_manual_merge")
            merge_final = await merge_restart.result()
            assert merge_final["state"] == "pr_opened"
            assert ("auto restart", "merge_execute") not in CALLS
            print("PASS worker restart preserves pending merge authorization and manual override", flush=True)
            snapshot = await wait(restart, "awaiting_plan_approval")
            await act(restart, snapshot)
            final = await restart.result()
            assert final["state"] == "pr_opened" and final["spent"] == 5
            assert final["discussion_spent"] == 1 and len(final["plan_versions"]) == 2
            assert CALLS.count(("restart recovery", "discuss")) == 1
            assert CALLS.count(("restart recovery", "publish")) == 1
            print("PASS worker replacement resumes persisted approval workflow", flush=True)


if __name__ == "__main__":
    asyncio.run(main())

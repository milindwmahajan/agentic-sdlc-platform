import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from langsmith.utils import LangSmithConflictError
from sdlc_platform.analytics_pricing import recorded_cost_range, run_cost
from sdlc_platform.live import activities, models, tracing
from sdlc_platform.live import workflow as flow
from sdlc_platform.live.policy import GateError


def response(monkeypatch, blocks, stop="end_turn"):
    monkeypatch.setattr(
        models,
        "post",
        lambda *a: {
            "content": blocks,
            "stop_reason": stop,
            "usage": {"input_tokens": 11, "output_tokens": 5},
        },
    )
    return models.ModelRequest("claude-sonnet-5-5", "system", "user", 100)


def test_only_final_text_is_used(monkeypatch):
    req = response(
        monkeypatch,
        [
            {"type": "thinking", "thinking": "private"},
            {"type": "redacted_thinking", "data": "private"},
            {"type": "text", "text": '{"status":'},
            {"type": "text", "text": '"failed"}'},
        ],
    )
    result = models.AnthropicProvider().generate(req, "fake")
    assert result.data == {"status": "failed"} and "private" not in repr(result)
    for blocks in (
        [],
        [{"type": "thinking"}],
        [{"type": "text", "text": "[]"}],
        [{"type": "text", "text": '{"status":"failed","status":"passed"}'}],
        [{"type": "text", "text": "{} {}"}],
        [{"type": "tool_use"}, {"type": "text", "text": "{}"}],
    ):
        with pytest.raises(GateError):
            models.AnthropicProvider().generate(response(monkeypatch, blocks), "fake")


@pytest.mark.parametrize("stop", ["end_turn", "max_tokens", "refusal"])
def test_rejected_review_is_charged_and_cannot_pass(monkeypatch, stop):
    monkeypatch.setattr(
        models,
        "configuration",
        lambda: {
            "roles": {"security_review": {"provider": "anthropic", "model": "claude-sonnet-5-5"}},
            "max_context_bytes": 100000,
            "max_output_tokens": 200,
            "prompt_version": "test",
        },
    )
    monkeypatch.setattr(models, "credential", lambda *a, **kw: "fake")
    monkeypatch.setattr(activities, "model_context", lambda *a: {})
    response(monkeypatch, [{"type": "text", "text": "malformed"}], stop)
    answer = activities.live_review.__wrapped__(
        {
            "kind": "security_review",
            "context": {"files": {}, "criteria": ["test"]},
            "files": {},
            "candidate": "sha",
        }
    )
    assert answer["evidence"]["status"] == "inconclusive"
    assert answer["usage"]["usage"]["total_tokens"] == 16
    assert "malformed" not in json.dumps(answer)


def test_unspecified_cache_duration_preserves_uncertainty():
    r = {
        "model_usage": [
            {
                "provider": "openai",
                "model": "gpt-6.2-sol",
                "usage": {
                    "input_tokens": 100,
                    "output_tokens": 10,
                    "total_tokens": 110,
                    "provider_usage": {"prompt_tokens_details": {"cache_write_tokens": 80}},
                },
            }
        ]
    }
    assert run_cost(r) is None
    assert recorded_cost_range(r) == pytest.approx([340 / 1e6, 540 / 1e6])
    assert recorded_cost_range({"model_usage": [{}]}) is None


def test_payload_roundtrip(monkeypatch):
    monkeypatch.setattr(
        activities.activity,
        "info",
        lambda: SimpleNamespace(workflow_id="w", workflow_run_id="r", activity_id="a", attempt=1),
    )

    @activities.guarded
    def inspect_candidate(request):
        return {"files": request["files"]}

    base = {"same": "x" * 180000, "changed": "old", "removed": "abc"}
    files = {"same": base["same"], "changed": "new", "added": ""}
    args = {"context": {"files": base}, "files": files}
    compact = flow.compact_candidate(args)
    assert len(json.dumps(compact)) < len(json.dumps(args)) * 0.55
    assert inspect_candidate(compact)["files"] == files


def test_duplicate_feedback_does_not_block_trace_completion(monkeypatch):
    client = Mock()
    client.create_feedback.side_effect = LangSmithConflictError("duplicate")
    monkeypatch.setattr(tracing, "_get_client", lambda: client)
    tracing.sync_snapshot_feedback(
        {"id": "r", "mode": "live", "plan_approval": {"actor": "owner"}, "state": "needs_attention"}
    )
    client.update_run.assert_called_once()


@pytest.mark.parametrize("mode", ["retry", "timeout", "cancel", "insufficient", "blocking", "both"])
def test_review_checkpoint(monkeypatch, mode):
    async def scenario():
        wf = flow.LiveWorkflow()
        roles = ("code_review", "security_review")
        reviews = {
            k: {
                "candidate": "sha",
                "kind": k,
                "status": "inconclusive" if i == 0 or mode == "both" else "passed",
            }
            for i, k in enumerate(roles)
        }
        if mode == "blocking":
            reviews["security_review"]["findings"] = ["do not publish"]
        wf.s = {
            "spent": 5,
            "reserved": 0,
            "budget": 5 if mode == "insufficient" else 7,
            "candidate": "sha",
            "revision": 1,
            "commands": {},
            "evidence": list(reviews.values()),
        }

        async def step(state, message):
            wf.s.update(state=state, revision=wf.s["revision"] + 1)

        wf.step = step

        async def wait(condition, timeout):
            assert not condition()
            if mode == "timeout":
                raise TimeoutError
            if mode == "cancel":
                wf.cancel_requested = True
                return
            cmd = {
                "action": "retry_reviews",
                "expected_revision": 2,
                "command_id": "1",
                "candidate": "sha",
                "confirmed": True,
            }
            for bad in ({"confirmed": False}, {"candidate": "other"}, {"expected_revision": 0}):
                assert (await wf.act({**cmd, **bad}))["status"] == "rejected"
            assert await wf.act(cmd) == await wf.act(cmd)
            assert condition()

        monkeypatch.setattr(flow.workflow, "wait_condition", wait)

        async def op(name, args, model_calls):
            assert name == "live_review" and args["candidate"] == "sha" and model_calls == 1
            return {"evidence": {"kind": args["kind"], "candidate": "sha", "status": "passed"}}

        wf.operation = AsyncMock(side_effect=op)
        if mode in ("timeout", "cancel"):
            with pytest.raises(flow.StopRun if mode == "timeout" else InterruptedError):
                await wf.retry_inconclusive({"candidate": "sha"}, reviews)
            wf.operation.assert_not_called()
            return
        await wf.retry_inconclusive({"candidate": "sha"}, reviews)
        if mode in ("blocking", "insufficient"):
            wf.operation.assert_not_called()
            return
        assert wf.operation.call_count == (2 if mode == "both" else 1)
        assert len(wf.s["prior_reviews"]) == wf.operation.call_count
        assert all(r["status"] == "passed" for r in wf.s["evidence"])

    asyncio.run(scenario())


def test_retry_requires_ready_runner(monkeypatch):
    from uuid import uuid4

    from sdlc_platform import api

    monkeypatch.setattr(api, "live_status", AsyncMock(return_value={"ready": False}))
    handle = AsyncMock()
    handle.describe.return_value = SimpleNamespace(status=api.WorkflowExecutionStatus.RUNNING)
    request = Mock()
    request.app.state.temporal.get_workflow_handle.return_value = handle
    command = api.Command(
        command_id=uuid4(), expected_revision=12, action="retry_reviews", confirmed=True, candidate="sha"
    )
    with pytest.raises(api.HTTPException) as exc:
        asyncio.run(api.apply_command("example", command, request))
    assert exc.value.status_code == 503
    handle.execute_update.assert_not_called()


def test_early_trace_has_no_dangling_parent(monkeypatch):
    monkeypatch.setattr(tracing, "_get_client", lambda: Mock())
    monkeypatch.setattr(tracing, "_resolve_root_dotted_order", lambda _: None)
    tree = Mock()
    monkeypatch.setattr(tracing, "RunTree", tree)
    with tracing.activity_span("unbound", "early"):
        pass
    assert "parent_run_id" not in tree.call_args.kwargs
    assert "trace_id" not in tree.call_args.kwargs


def test_fixture_preflight_protects_state_and_review_budget(monkeypatch):
    from sdlc_platform.live.repair_context import state_fixture_issues

    path = "tests/test_generated.py"
    files = {
        path: 'monkeypatch.setattr(app.state,"task_store",store)',
        "tests/test_bad.py": "def :",
        "README.md": "",
    }
    assert not state_fixture_issues(files, {})
    baseline = {"src/main.py": "app = FastAPI()"}
    assert not state_fixture_issues(files, {**baseline, **files})
    issues = state_fixture_issues(files, baseline)
    assert issues[0]["code"] == "STATE-FIXTURE"
    monkeypatch.setattr(flow.workflow, "patched", lambda _: True)
    wf = flow.LiveWorkflow()
    wf.s = {"spent": 5, "budget": 7, "reserved": 0, "cycle": 2}
    wf.operation = AsyncMock(return_value={"files": files, "issues": issues})
    wf.step = AsyncMock()
    with pytest.raises(flow.StopRun):
        asyncio.run(wf.checked_candidate({}, files, [path]))
    assert wf.operation.call_count == 1
    assert wf.step.call_args.args[0] == "needs_attention"


def test_terminal_persist_replay_does_not_export_twice(monkeypatch):
    client = Mock()
    monkeypatch.setattr(tracing, "_get_client", lambda: client)
    monkeypatch.setattr(tracing, "_completed_exports", tracing.OrderedDict.fromkeys(range(512)))
    snapshot = {"id": "trace-run", "state": "needs_attention", "mode": "live", "revision": 4}
    first = tracing.sync_snapshot_feedback(snapshot)
    assert first and tracing.sync_snapshot_feedback(snapshot) == first
    client.update_run.assert_called_once()
    assert len(tracing._completed_exports) == 512


def test_capacity_fixture_original_and_corrected_pair():
    from sdlc_platform.live.repair_context import state_fixture_issues

    path = "tests/test_capacity.py"
    baseline = {"main.py": "app = FastAPI()"}
    before = """monkeypatch.setattr(app.state, "task_store", store)
monkeypatch.delattr(app.state, "task_store")
patch.object(app.state, "task_store", store)"""
    after = """def isolated():
    original = app.state.task_store
    try:
        app.state.task_store = fresh()
        yield
    finally:
        app.state.task_store = original"""
    assert [i["line"] for i in state_fixture_issues({path: before}, baseline)] == [1, 2, 3]
    assert not state_fixture_issues({path: after}, baseline)


def test_unconfirmed_operation_blocks_retry_and_keeps_authorization(monkeypatch):
    from sdlc_platform.prs import service

    wf = flow.LiveWorkflow()
    wf.s = {
        "operations": [],
        "id": "run",
        "spent": 0,
        "budget": 7,
        "reserved": 0,
        "approved_plan": "digest",
        "mode": "live",
        "state": "needs_attention",
        "revision": 1,
        "model_usage": [],
    }
    wf.persist = AsyncMock()
    execute = AsyncMock(side_effect=TimeoutError)
    monkeypatch.setattr(flow.workflow, "execute_activity", execute)
    with pytest.raises(TimeoutError):
        asyncio.run(wf.operation("live_implement", {}, model_calls=1))
    op = wf.s["operations"][0]
    assert op["id"] == "run/1" and op["approval"] == "digest" and op["outcome"] == "unconfirmed"
    assert wf.s["reserved"] == 1 and execute.call_count == 1
    monkeypatch.setattr(service, "get_snapshot", lambda _: wf.s)
    with pytest.raises(GateError, match="Unconfirmed"):
        service.request_retry("run", 1)
    wf.s["reserved"] = 0
    with pytest.raises(GateError, match="Unconfirmed"):
        service.request_retry("run", 1)
    execute.side_effect = None
    execute.return_value = {"number": 11}
    asyncio.run(wf.operation("live_publish", {}, attempts=2))
    assert wf.s["pr"] == {"number": 11} and wf.s["operations"][-1]["pr_number"] == 11

    async def cancel():
        wf.cancel_requested = True

    wf.persist = cancel
    with pytest.raises(InterruptedError):
        asyncio.run(wf.operation("live_implement", {}, model_calls=1))
    assert wf.s["operations"][-1]["outcome"] == "not_started" and not wf.s["reserved"]

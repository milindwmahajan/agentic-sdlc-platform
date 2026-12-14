"""Tests for configurable plan_approval_mode (manual default vs opt-in auto_when_clear)."""

from __future__ import annotations

import asyncio
from copy import deepcopy
from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sdlc_platform import api
from sdlc_platform.live import activities, models, tracing
from sdlc_platform.live.policy import mapped_plan
from sdlc_platform.live.workflow import LiveWorkflow
from sdlc_platform.repositories import store
from sdlc_platform.repositories.models import RepositoryInput

RAW_PLAN = {
    "steps": ["Implement validated endpoint"],
    "risks": [],
    "decisions": [],
    "questions": [],
    "acceptance_tests": [{"criterion_id": "AC-1", "tests": ["Verify behavior"]}],
}


def test_repository_input_plan_approval_mode_defaults_and_validation() -> None:
    default_repo = RepositoryInput(slug="org/app", display_name="App")
    assert default_repo.plan_approval_mode == "manual"

    auto_repo = RepositoryInput(
        slug="org/app",
        display_name="App",
        plan_approval_mode="auto_when_clear",
    )
    assert auto_repo.plan_approval_mode == "auto_when_clear"

    with pytest.raises(ValidationError):
        RepositoryInput(slug="org/app", display_name="App", plan_approval_mode="always_auto")


def test_repository_execution_attaches_plan_approval_mode_only_when_auto(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    base_item = {
        "slug": "org/app",
        "default_branch": "main",
        "revision": 2,
        "status": "ready",
        "stack_adapter": "python-pytest-ruff",
        "allowed_paths": ["src/**"],
        "protected_paths": [],
        "test_command": ["pytest", "tests"],
        "lint_command": ["ruff", "check", "."],
    }

    monkeypatch.setattr(store, "get", lambda slug: {**base_item, "plan_approval_mode": "manual"})
    manual_exec = store.execution("org/app")
    assert "plan_approval_mode" not in manual_exec

    monkeypatch.setattr(store, "get", lambda slug: {**base_item, "plan_approval_mode": "auto_when_clear"})
    auto_exec = store.execution("org/app")
    assert auto_exec["plan_approval_mode"] == "auto_when_clear"


def test_live_prepare_plan_approval_mode_precedence(monkeypatch: pytest.MonkeyPatch) -> None:
    class DummyGH:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def base(self):
            return {"sha": "b" * 40, "tree": "t" * 40}

        def files(self, tree):
            return {"src/app.py": "x = 1\n", "pyproject.toml": "[project]\nname='x'\n"}

        def issue(self, num):
            return None

        def fresh(self, ctx):
            return None

    repo_mode = {"value": "manual"}

    def fake_profile():
        p = {
            "id": "test-prof",
            "repository": "org/app",
            "branch": "main",
            "manifest_hashes": {},
            "allowed_paths": ["src/**"],
            "protected_paths": [],
            "max_calls": 7,
            "max_repairs": 2,
            "max_context_bytes": 180000,
            "max_completion_tokens": 24000,
        }
        if repo_mode["value"] != "manual":
            p["plan_approval_mode"] = repo_mode["value"]
        return p

    monkeypatch.delenv("SDLC_REPOSITORY_REGISTRY", raising=False)
    monkeypatch.setattr(activities, "GitHub", DummyGH)
    monkeypatch.setattr(activities, "profile", fake_profile)
    monkeypatch.setattr(activities, "validate_run_configuration", lambda cfg: None)
    monkeypatch.setattr(activities, "validate_model_access", lambda cfg: None)
    monkeypatch.setattr(activities, "image_id", lambda: "sha256:" + "a" * 64)
    monkeypatch.setattr(
        activities,
        "verify",
        lambda files, orig, sha: [
            {"kind": kind, "status": "passed", "tests": 1, "candidate": sha}
            for kind in ("lint", "unit_tests", "regression_tests")
        ],
    )
    monkeypatch.setattr(activities.activity, "in_activity", lambda: False)
    monkeypatch.setattr(
        activities.activity,
        "info",
        lambda: SimpleNamespace(workflow_id="wf-1", workflow_run_id="wr-1", activity_id="act-1", attempt=1),
    )
    monkeypatch.setattr(activities.tracing, "ensure_root_run", lambda *a, **kw: None)
    monkeypatch.setattr(
        activities.Model,
        "complete",
        lambda self, role, instr, ctx: (deepcopy(RAW_PLAN), {"role": role}),
    )

    cfg = {
        "roles": {r: {"provider": "openai", "model": "gpt-4.1"} for r in models.ROLES},
        "max_output_tokens": 1200,
        "max_calls": 7,
        "max_repairs": 2,
        "max_context_bytes": 180000,
        "prompt_version": "test",
    }
    base_req = {
        "title": "Test",
        "requirement": "Implement endpoint",
        "criteria": ["C1"],
        "_model_config": cfg,
    }

    # 1. Default manual
    res_default = activities.live_prepare(dict(base_req))
    assert "plan_approval_mode" not in res_default["context"]

    from sdlc_platform.live.task_contracts import approval_digest

    monkeypatch.setenv("SDLC_CRITERION_PILOT_REPOSITORY", "org/app")
    strict = activities.live_prepare(dict(base_req))["context"]
    assert strict["criterion_policy"] == "require_independent_cases_v1"
    assert approval_digest(strict) != approval_digest(res_default["context"])
    with pytest.raises(activities.GateError, match="criterion evidence missing"):
        activities.live_publish.__wrapped__({"context": strict, "evidence": [], "candidate": "sha"})

    # 2. Per-run auto overrides manual repo
    res_run_auto = activities.live_prepare({**base_req, "_plan_approval_mode": "auto_when_clear"})
    assert res_run_auto["context"]["plan_approval_mode"] == "auto_when_clear"
    assert "criterion_policy" not in res_run_auto["context"]

    # 3. Repo auto_when_clear inherited when run does not specify
    repo_mode["value"] = "auto_when_clear"
    res_repo_auto = activities.live_prepare(dict(base_req))
    assert res_repo_auto["context"]["plan_approval_mode"] == "auto_when_clear"

    # 4. Per-run manual overrides repo auto_when_clear
    res_run_manual = activities.live_prepare({**base_req, "_plan_approval_mode": "manual"})
    assert "plan_approval_mode" not in res_run_manual["context"]


def test_api_create_live_forwards_plan_approval_mode(
    monkeypatch: pytest.MonkeyPatch, tmp_path, direct_dispatch_stub
) -> None:
    for role in models.ROLES:
        for suffix in ("MODEL", "PROVIDER", "REASONING_EFFORT"):
            monkeypatch.delenv(f"LIVE_{role.upper()}_{suffix}", raising=False)
    monkeypatch.setenv("LIVE_MODEL", "model-a")
    monkeypatch.setenv("LIVE_MODEL_PROVIDER", "openai")
    monkeypatch.setenv("LIVE_OPENAI_API_KEY", "fake-key")
    monkeypatch.setenv("SDLC_PROVIDERS_ENV_FILE", str(tmp_path / "missing.env"))
    cat_path = tmp_path / "catalog.json"
    cat_path.write_text('[{"provider":"openai","model":"model-a"}]', encoding="utf-8")
    monkeypatch.setenv("LIVE_MODEL_CATALOG", str(cat_path))

    from sdlc_platform.live import catalog

    cat = catalog.model_catalog()

    async def fake_status():
        return {"ready": True, "model_catalog": cat, "model_config": models.configuration()}

    monkeypatch.setattr(api, "live_status", fake_status)
    monkeypatch.setattr(api, "get_snapshot", lambda _: None)
    monkeypatch.setattr(api, "get_model_profile", lambda: {"revision": 0, "selection": cat["defaults"]})
    dispatched: list[dict] = []

    async def fake_start(*args, **kwargs):
        dispatched.append(args[1])

    api.app.state.temporal = SimpleNamespace(start_workflow=fake_start)
    client = TestClient(api.app)
    base_body = {
        "title": "Add sticky cards",
        "requirement": "Update board cards with semantic colors.",
        "criteria": ["Sticky colors appear cleanly"],
    }

    def post_run(extra: dict):
        return client.post(
            "/v1/live/runs",
            json={**base_body, **extra},
            headers={
                "Origin": "http://127.0.0.1:4180",
                "X-SDLC-Client": "local-demo",
                "Idempotency-Key": str(uuid4()),
            },
        )

    assert post_run({}).status_code == 202
    assert "_plan_approval_mode" not in dispatched[-1]

    assert post_run({"plan_approval_mode": "repository_default"}).status_code == 202
    assert "_plan_approval_mode" not in dispatched[-1]

    assert post_run({"plan_approval_mode": "auto_when_clear"}).status_code == 202
    assert dispatched[-1]["_plan_approval_mode"] == "auto_when_clear"

    assert post_run({"plan_approval_mode": "manual"}).status_code == 202
    assert dispatched[-1]["_plan_approval_mode"] == "manual"

    assert post_run({"plan_approval_mode": "always"}).status_code == 422

    monkeypatch.setattr("sdlc_platform.repositories.context.plan_approval_mode", lambda: "auto_when_clear")
    before = len(dispatched)
    mismatch = post_run({"expected_plan_approval_mode": "manual"})
    assert mismatch.status_code == 409 and "Repository plan approval changed" in mismatch.text
    assert post_run({"issue_number": 12, "expected_plan_approval_mode": "manual"}).status_code == 409
    assert len(dispatched) == before
    assert post_run({"expected_plan_approval_mode": "auto_when_clear"}).status_code == 202
    assert "_plan_approval_mode" not in dispatched[-1]

    imported = []

    async def broker(request, args):
        imported.append(args)
        return {"id": "fixture-issue", "outcome": "queued"}

    monkeypatch.setattr("sdlc_platform.tickets.routes.broker", broker)
    headers = {
        "Origin": "http://127.0.0.1:4180",
        "X-SDLC-Client": "local-demo",
        "Idempotency-Key": str(uuid4()),
    }
    assert client.post("/v1/live/runs", json={}, headers=headers).status_code == 422
    response = client.post(
        "/v1/live/runs",
        json={"issue_number": 12, "expected_plan_approval_mode": "auto_when_clear"},
        headers=headers,
    )
    assert response.status_code == 202
    assert imported == [{"action": "import_start", "number": 12}]

    from sdlc_platform import dispatch

    async def retry_dispatch(_client, _run_id):
        pass

    monkeypatch.setattr(dispatch, "dispatch_one", retry_dispatch)
    original_submission = {**base_body, "issue_number": None, "expected_plan_approval_mode": "manual"}
    monkeypatch.setattr(api, "get_snapshot", lambda _: {"request_digest": api.digest(original_submission)})
    monkeypatch.setattr(
        dispatch, "get", lambda _: {"status": "conflict", "reason": "Stored dispatch conflict"}
    )
    replay = post_run({"expected_plan_approval_mode": "manual"})
    assert replay.status_code == 409 and replay.json()["detail"] == "Stored dispatch conflict"


def _setup_live_workflow_monkeypatches(
    monkeypatch: pytest.MonkeyPatch,
    context: dict,
    wait_fn,
) -> list[str]:
    calls: list[str] = []
    monkeypatch.setattr("sdlc_platform.live.workflow.workflow.now", lambda: datetime.now(UTC))
    monkeypatch.setattr(
        "sdlc_platform.live.workflow.workflow.info", lambda: SimpleNamespace(workflow_id="live-auto")
    )
    monkeypatch.setattr("sdlc_platform.live.workflow.workflow.patched", lambda _: True)
    monkeypatch.setattr("sdlc_platform.live.workflow.workflow.all_handlers_finished", lambda: True)
    monkeypatch.setattr("sdlc_platform.live.workflow.workflow.wait_condition", wait_fn)

    async def fake_activity(name, value, **kwargs):
        calls.append(name)
        if name == "persist":
            return None
        if name == "live_prepare":
            return {"context": context}
        if name == "live_implement":
            return {"files": {"src/app.py": "x = 2\n"}}
        if name == "live_preflight":
            return {"files": value["files"], "issues": []}
        if name == "live_test_author":
            return {"files": value["files"]}
        if name == "live_seal":
            return {"candidate": "cand-sha"}
        if name == "live_tests":
            return {
                "evidence": [
                    {"kind": kind, "status": "passed", "tests": 1, "candidate": value["candidate"]}
                    for kind in ("lint", "unit_tests", "regression_tests")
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
            return {"number": 7, "url": "https://github.com/org/app/pull/7"}
        raise AssertionError(name)

    monkeypatch.setattr("sdlc_platform.live.workflow.workflow.execute_activity", fake_activity)
    return calls


def test_workflow_auto_approves_clear_plan_without_human_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    async def check() -> None:
        w = LiveWorkflow()
        approval_waits = 0

        async def wait(predicate, **kwargs):
            nonlocal approval_waits
            if predicate():
                return
            approval_waits += 1
            raise AssertionError("wait_condition must not pause for clear auto-approved plan")

        context = {
            "requirement": "Implement endpoint",
            "criteria": ["Verify behavior"],
            "plan": mapped_plan(deepcopy(RAW_PLAN), ["Verify behavior"]),
            "base": {"sha": "base"},
            "issue": None,
            "baseline": [],
            "profile": {"id": "p1", "repository": "org/app"},
            "image": "sha256:img",
            "model_config": {"roles": {}},
            "plan_approval_mode": "auto_when_clear",
        }
        calls = _setup_live_workflow_monkeypatches(monkeypatch, context, wait)
        result = await w.run(
            {"title": "Clear", "requirement": "Implement endpoint", "criteria": ["Verify behavior"]}
        )
        assert result["state"] == "pr_opened"
        assert result["plan_approval_mode"] == "auto_when_clear"
        assert result["plan_approval"]["actor"] == "policy:auto_when_clear"
        assert result["plan_approval"]["mode"] == "auto_when_clear"
        assert result["plan_approval"]["digest"] == result["plan_digest"]
        assert result["approved_plan"] == result["plan_digest"]
        assert approval_waits == 0
        assert "live_publish" in calls

    asyncio.run(check())


def test_workflow_auto_mode_fails_closed_when_blocking_questions_exist(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def check() -> None:
        w = LiveWorkflow()
        waited_states: list[str] = []

        async def wait(predicate, **kwargs):
            if predicate():
                return
            waited_states.append(w.s["state"])
            w.cancel_requested = True

        plan = mapped_plan(deepcopy(RAW_PLAN), ["Verify behavior"])
        plan["questions"] = ["Should empty titles return 400 or 422?"]
        context = {
            "requirement": "Implement endpoint",
            "criteria": ["Verify behavior"],
            "plan": plan,
            "base": {"sha": "base"},
            "issue": None,
            "baseline": [],
            "profile": {"id": "p1", "repository": "org/app"},
            "image": "sha256:img",
            "model_config": {"roles": {}},
            "plan_approval_mode": "auto_when_clear",
        }
        calls = _setup_live_workflow_monkeypatches(monkeypatch, context, wait)
        result = await w.run(
            {"title": "Ambiguous", "requirement": "Implement endpoint", "criteria": ["Verify behavior"]}
        )
        assert result["state"] == "cancelled"
        assert waited_states == ["awaiting_plan_approval"]
        assert w.s["approved_plan"] is None
        assert w.s.get("plan_approval") is None
        assert "live_implement" not in calls

    asyncio.run(check())


def test_tracing_sync_snapshot_feedback_distinguishes_auto_vs_human_approval(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    created: list[tuple[str, float, str]] = []

    class DummyClient:
        def create_feedback(self, **kwargs):
            created.append((kwargs["key"], kwargs["score"], kwargs["comment"]))

    monkeypatch.setattr(tracing, "_get_client", lambda: DummyClient())

    emitted_auto = tracing.sync_snapshot_feedback(
        {
            "id": "live-auto-1",
            "mode": "live",
            "state": "implementing",
            "plan_approval": {"mode": "auto_when_clear", "actor": "policy:auto_when_clear", "digest": "d1"},
        }
    )
    assert emitted_auto == ["plan_auto_approved"]
    assert created[0][0] == "plan_auto_approved"

    emitted_human = tracing.sync_snapshot_feedback(
        {
            "id": "live-human-1",
            "mode": "live",
            "state": "implementing",
            "plan_approval": {"actor": "owner", "digest": "d2"},
        }
    )
    assert emitted_human == ["human_plan_approved"]
    assert created[1][0] == "human_plan_approved"


@pytest.mark.parametrize(
    "outcome,limit,attempts",
    [
        ("undersized", 4, 0),
        ("repair", 7, 2),
        ("fixed", 6, 2),
        ("invalid", 10, 2),
        ("invalid", 5, 1),
        ("policy", 10, 1),
    ],
)
def test_implementation_correction_is_bounded(monkeypatch, outcome, limit, attempts):
    async def check():
        async def wait(predicate, **kwargs):
            assert predicate()

        context = {
            "requirement": "Implement endpoint",
            "criteria": ["Verify behavior"],
            "plan": mapped_plan(deepcopy(RAW_PLAN), ["Verify behavior"]),
            "base": {"sha": "base"},
            "issue": None,
            "baseline": [],
            "profile": {
                "id": "p1",
                "repository": "org/app",
                "max_calls": 10 if limit == 5 else limit,
                "execution_call_limit": 5 if limit == 5 else 10,
            },
            "image": "sha256:img",
            "model_config": {"roles": {}},
            "plan_approval_mode": "auto_when_clear",
        }
        calls = _setup_live_workflow_monkeypatches(monkeypatch, context, wait)
        from sdlc_platform.live.workflow import workflow

        execute = workflow.execute_activity
        requests = []

        async def dispatch(name, value, **kwargs):
            if outcome == "repair":
                if name == "live_preflight":
                    return {"files": value["files"], "issues": [{"kind": "lint", "code": "F821"}]}
                if name == "live_repair":
                    calls.append(name)
                    return {"files": {"src/app.py": "x = 3"}}
            if name == "live_implement":
                requests.append(value)
                if len(requests) == 1 or outcome == "invalid":
                    result = {
                        "error": "rejected",
                        "stop_code": "implementation_schema",
                        "usage": {"role": "implementer"},
                    }
                    if outcome != "policy":
                        result["schema_feedback"] = "files (missing)"
                    return result
            return await execute(name, value, **kwargs)

        monkeypatch.setattr(workflow, "execute_activity", dispatch)
        result = await LiveWorkflow().run(
            {"title": "Correction", "requirement": "Implement endpoint", "criteria": ["Verify behavior"]}
        )
        assert result["budget"] == limit
        assert len(requests) == attempts
        assert "implementation_correction" not in context
        if attempts == 2:
            assert "files (missing)" in requests[1]["implementation_correction"]
        if outcome in {"repair", "undersized"}:
            assert result["stop_code"] == "verification_budget"
            assert calls.count("live_repair") == (1 if outcome == "repair" else 0)
            assert "live_review" not in calls and "live_test_author" not in calls
        if outcome == "fixed":
            assert "stop_code" not in result
        assert result["spent"] == {"fixed": 6, "repair": 4}.get(outcome, 1 + attempts)
        assert result["reserved"] == 0
        assert ("live_publish" in calls) == (outcome == "fixed")
        assert result["state"] == ("pr_opened" if outcome == "fixed" else "needs_attention")

    asyncio.run(check())


def test_reviews_require_capacity_for_both_agents(monkeypatch):
    from unittest.mock import AsyncMock

    from sdlc_platform.live.workflow import StopRun

    live = LiveWorkflow()
    live.reserve_verification = True
    live.s = {"budget": 7, "spent": 5, "reserved": 1}
    monkeypatch.setattr(live, "step", AsyncMock())
    monkeypatch.setattr(live, "operation", AsyncMock())
    with pytest.raises(StopRun):
        asyncio.run(live.run_reviews({}))
    live.operation.assert_not_awaited()
    assert live.s["stop_code"] == "verification_budget"


def test_low_disk_blocks_even_a_previously_queued_model_request(monkeypatch):
    from sdlc_platform.live.policy import GateError

    monkeypatch.setattr("sdlc_platform.operations.disk", lambda path: {"status": "blocked", "free_bytes": 0})
    with pytest.raises(GateError, match="disk space"):
        models.Model().complete("planner", "", {})


def test_short_budget_rejected_before_planning():
    from sdlc_platform.live.policy import GateError

    with pytest.raises(GateError, match="Execution budget"):
        activities.live_prepare.__wrapped__({"_repository_profile": {"max_calls": 4}})

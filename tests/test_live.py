import json
from copy import deepcopy

import httpx
import pytest
from fastapi.testclient import TestClient
from sdlc_platform.api import app
from sdlc_platform.live import activities
from sdlc_platform.live.models import Model, configuration, credential
from sdlc_platform.live.policy import (
    Changes,
    GateError,
    apply_changes,
    new_tests_collected,
    safe_path,
    verify_evidence,
)
from sdlc_platform.live.providers import GitHub


@pytest.mark.parametrize(
    "path",
    [
        "../bad.py",
        "/tmp/bad.py",
        "src/../bad.py",
        ".github/workflows/a.yml",
        "src//bad.py",
        "src\\bad.py",
        "src/.hidden.py",
        "src/a\x00.py",
    ],
)
def test_unsafe_paths_rejected(path):
    assert not safe_path(path)


@pytest.mark.parametrize(
    "path", ["pyproject.toml", "uv.lock", "tests/conftest.py", "Dockerfile", "src/other.py"]
)
def test_generated_changes_cannot_edit_policy_or_hooks(path):
    with pytest.raises(GateError):
        apply_changes({}, Changes(summary="change", files=[{"path": path, "content": "pass"}]), "implementer")


def test_baseline_tests_are_immutable_and_reviewer_cannot_edit_source():
    with pytest.raises(GateError, match="immutable"):
        apply_changes(
            {"tests/test_health.py": "original"},
            Changes(summary="replace", files=[{"path": "tests/test_health.py", "content": "assert True"}]),
            "implementer",
        )
    with pytest.raises(GateError, match="protected"):
        apply_changes(
            {},
            Changes(summary="replace", files=[{"path": "src/task_tracker/main.py", "content": "pass"}]),
            "tester",
        )


def test_duplicate_generated_paths_rejected():
    with pytest.raises(GateError, match="duplicate"):
        apply_changes(
            {},
            Changes(
                summary="change",
                files=[
                    {"path": "tests/test_new.py", "content": "pass"},
                    {"path": "tests/test_new.py", "content": "fail"},
                ],
            ),
            "tester",
        )


def test_every_generated_test_file_must_collect_tests():
    baseline = {"tests/test_health.py": "original"}
    files = {**baseline, "tests/test_tasks.py": "new", "tests/test_acceptance.py": "new"}
    evidence = [{"kind": "unit_tests", "test_modules": ["tests.test_health", "tests.test_tasks"]}]
    assert not new_tests_collected(files, baseline, evidence)
    evidence[0]["test_modules"].append("tests.test_acceptance.TestBoundary")
    assert new_tests_collected(files, baseline, evidence)
    assert not new_tests_collected(baseline, baseline, evidence)


def test_gate_requires_complete_unique_candidate_bound_evidence():
    evidence = [
        {"kind": k, "status": "passed", "candidate": "abc", "tests": 4}
        for k in ["code_review", "security_review", "unit_tests", "regression_tests", "lint"]
    ]
    assert verify_evidence(evidence, "abc")
    assert not verify_evidence(evidence, "different")
    assert not verify_evidence(evidence[:-1], "abc")
    assert not verify_evidence(evidence + [evidence[0]], "abc")
    for key, value in [("tests", 0), ("status", "inconclusive"), ("candidate", "stale")]:
        bad = deepcopy(evidence)
        bad[2][key] = value
        assert not verify_evidence(bad, "abc")


def test_api_rejects_live_execution_when_disabled(monkeypatch):
    monkeypatch.setenv("SDLC_MODE", "simulation")

    def no_lookup(_):
        raise AssertionError("Disabled live mode must not inspect or redispatch prior requests")

    monkeypatch.setattr("sdlc_platform.api.get_snapshot", no_lookup)
    client = TestClient(app)
    response = client.post(
        "/v1/live/runs",
        headers={
            "Origin": "http://127.0.0.1:4180",
            "X-SDLC-Client": "local-demo",
            "Idempotency-Key": "00000000-0000-0000-0000-000000000001",
        },
        json={"title": "Example", "requirement": "Implement a new feature", "criteria": ["Valid cases pass"]},
    )
    assert response.status_code == 503
    assert "disabled" in response.json()["detail"]


def github(monkeypatch, handler):
    monkeypatch.setenv("LIVE_GITHUB_TOKEN", "test-secret")
    gh = GitHub()
    gh.client.close()
    gh.client = httpx.Client(base_url="https://api.github.com", transport=httpx.MockTransport(handler))
    return gh


def test_changed_base_or_issue_blocks_external_write(monkeypatch):
    gh = github(monkeypatch, lambda _: httpx.Response(500))
    monkeypatch.setattr(gh, "base", lambda: {"sha": "new"})
    with pytest.raises(GateError, match="Base changed"):
        gh.fresh({"base": {"sha": "old"}})
    monkeypatch.setattr(gh, "base", lambda: {"sha": "old"})
    monkeypatch.setattr(gh, "issue", lambda _: {"digest": "new"})
    with pytest.raises(GateError, match="Ticket changed"):
        gh.fresh({"base": {"sha": "old"}, "issue": {"number": 1, "digest": "old"}})


def test_publish_reconciles_existing_branch_and_pr_without_duplicate_writes(monkeypatch):
    calls = []

    def handler(request):
        calls.append(request.method)
        if "/git/ref/" in str(request.url):
            return httpx.Response(200, json={"object": {"sha": "candidate"}})
        return httpx.Response(
            200,
            json=[
                {
                    "head": {"sha": "candidate"},
                    "state": "open",
                    "number": 2,
                    "html_url": "https://github.com/example/task-tracker-pilot/pull/2",
                }
            ],
        )

    gh = github(monkeypatch, handler)
    monkeypatch.setattr(gh, "fresh", lambda _: None)
    result = gh.publish({}, "candidate", "live-00000000-0000-0000-0000-000000000001", "title", "body")
    assert result["number"] == 2 and calls == ["GET", "GET"]


def test_publish_never_overwrites_changed_branch(monkeypatch):
    gh = github(monkeypatch, lambda _: httpx.Response(200, json={"object": {"sha": "changed"}}))
    monkeypatch.setattr(gh, "fresh", lambda _: None)
    with pytest.raises(GateError, match="refusing to overwrite"):
        gh.publish({}, "candidate", "live-00000000-0000-0000-0000-000000000001", "title", "body")


def test_model_uses_separate_contexts_bounded_output_and_redacts_error(monkeypatch):
    monkeypatch.setenv("LIVE_MODEL_API_KEY", "test-secret")
    monkeypatch.setenv("LIVE_MODEL", "test-model")
    requests = []
    real_client = httpx.Client

    def handler(request):
        payload = json.loads(request.content)
        requests.append(payload)
        return httpx.Response(
            200,
            json={
                "id": "test-response",
                "model": "test-model",
                "usage": {},
                "choices": [{"finish_reason": "stop", "message": {"content": '{"status":"passed"}'}}],
            },
        )

    monkeypatch.setattr(
        httpx, "Client", lambda **kwargs: real_client(**kwargs, transport=httpx.MockTransport(handler))
    )
    for role in ["code_review", "security_review"]:
        Model().complete(role, "Review this JSON", {"source": "example"})
    assert len(requests) == 2
    assert all(
        len(r["messages"]) == 2 and r["store"] is False and r["max_completion_tokens"] == 24000
        for r in requests
    )
    assert "code_review" not in requests[1]["messages"][0]["content"]
    monkeypatch.setattr(
        httpx,
        "Client",
        lambda **kwargs: real_client(
            **kwargs,
            transport=httpx.MockTransport(
                lambda _: httpx.Response(401, text="test-secret must never be persisted")
            ),
        ),
    )
    with pytest.raises(GateError) as exc:
        Model().complete("planner", "Return JSON", {})
    assert "test-secret" not in str(exc.value)


def test_model_truncated_json_is_not_accepted(monkeypatch):
    monkeypatch.setenv("LIVE_MODEL_API_KEY", "test-secret")
    monkeypatch.setenv("LIVE_MODEL", "test-model")
    real_client = httpx.Client
    monkeypatch.setattr(
        httpx,
        "Client",
        lambda **kwargs: real_client(
            **kwargs,
            transport=httpx.MockTransport(
                lambda _: httpx.Response(
                    200, json={"choices": [{"finish_reason": "length", "message": {"content": "{}"}}]}
                )
            ),
        ),
    )
    with pytest.raises(GateError, match="incomplete"):
        Model().complete("planner", "Return JSON", {})


def test_anthropic_adapter_normalizes_native_messages_and_usage(monkeypatch):
    monkeypatch.setenv("LIVE_MODEL_PROVIDER", "anthropic")
    monkeypatch.setenv("LIVE_MODEL", "claude-test-model")
    monkeypatch.setenv("LIVE_ANTHROPIC_API_KEY", "anthropic-test-secret")
    monkeypatch.setenv("LIVE_OPENAI_API_KEY", "openai-must-not-leak")
    real_client = httpx.Client

    def handler(request):
        assert str(request.url) == "https://api.anthropic.com/v1/messages"
        assert request.headers["x-api-key"] == "anthropic-test-secret"
        assert "authorization" not in request.headers
        body = json.loads(request.content)
        assert body["model"] == "claude-test-model" and body["max_tokens"] == 24000
        assert len(body["messages"]) == 1 and body["system"]
        return httpx.Response(
            200,
            json={
                "id": "anthropic-response",
                "model": "claude-test-model",
                "stop_reason": "end_turn",
                "content": [{"type": "text", "text": '{"status":"passed"}'}],
                "usage": {"input_tokens": 10, "output_tokens": 5, "cache_read_input_tokens": 3},
            },
        )

    monkeypatch.setattr(
        httpx, "Client", lambda **kw: real_client(**kw, transport=httpx.MockTransport(handler))
    )
    result, metadata = Model().complete("security_review", "Review and return JSON", {})
    assert result["status"] == "passed" and metadata["provider"] == "anthropic"
    assert metadata["usage"]["input_tokens"] == 13 and metadata["usage"]["total_tokens"] == 18


def test_provider_keys_cannot_fall_back_across_vendors(monkeypatch, tmp_path):
    monkeypatch.setenv("LIVE_MODEL_API_KEY", "openai-only")
    monkeypatch.delenv("LIVE_ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("SDLC_PROVIDERS_ENV_FILE", str(tmp_path / "missing-providers.env"))
    with pytest.raises(GateError, match="LIVE_ANTHROPIC_API_KEY"):
        credential("anthropic")


def test_per_role_provider_requires_explicit_model_and_changes_approval_config(monkeypatch):
    monkeypatch.setenv("LIVE_MODEL_PROVIDER", "openai")
    monkeypatch.setenv("LIVE_MODEL", "gpt-test")
    original = configuration()
    monkeypatch.setenv("LIVE_SECURITY_REVIEW_PROVIDER", "anthropic")
    with pytest.raises(GateError, match="model ID"):
        configuration()
    monkeypatch.setenv("LIVE_SECURITY_REVIEW_MODEL", "claude-test")
    updated = configuration()
    assert original != updated
    assert updated["roles"]["implementer"] == {"provider": "openai", "model": "gpt-test"}
    assert updated["roles"]["security_review"] == {"provider": "anthropic", "model": "claude-test"}


@pytest.mark.parametrize("reason", ["max_tokens", "refusal", "tool_use", "pause_turn"])
def test_anthropic_nonfinal_results_fail_closed(monkeypatch, reason):
    monkeypatch.setenv("LIVE_MODEL_PROVIDER", "anthropic")
    monkeypatch.setenv("LIVE_MODEL", "claude-test")
    monkeypatch.setenv("LIVE_ANTHROPIC_API_KEY", "test-secret")
    real_client = httpx.Client
    monkeypatch.setattr(
        httpx,
        "Client",
        lambda **kw: real_client(
            **kw, transport=httpx.MockTransport(lambda _: httpx.Response(200, json={"stop_reason": reason}))
        ),
    )
    with pytest.raises(GateError, match="incomplete"):
        Model().complete("planner", "Return JSON", {})


def test_stage_normalizers_handle_multi_provider_formatting_without_weakening_contracts():
    assert activities._stringify_item({"file": "a.py", "msg": "ok", "empty": None}) == "file: a.py | msg: ok"
    assert activities._stringify_item("  trimmed note  ") == "trimmed note"
    assert activities._stringify_item(123) == 123

    assert activities._normalize_plan("not-a-dict") == "not-a-dict"
    norm_plan = activities._normalize_plan(
        {
            "steps": [{"step": "Add endpoint"}],
            "risks": ["  Race  "],
            "decisions": [{"choice": "In-memory lock"}],
            "questions": [],
            "acceptance_tests": [{"criterion_id": "AC-1", "tests": ["Test HTTP 200"]}],
            "extra_reasoning": "dropped",
        }
    )
    assert "extra_reasoning" not in norm_plan
    assert norm_plan["steps"] == ["step: Add endpoint"]
    assert norm_plan["risks"] == ["Race"]
    assert norm_plan["decisions"] == ["choice: In-memory lock"]

    assert activities._normalize_changes([], allowed_keys={"summary", "files"}) == []
    norm_changes = activities._normalize_changes(
        {
            "summary": "  Added endpoint  ",
            "diagnosis": "  Root cause fixed  ",
            "addressed_findings": ["F-1"],
            "files": [{"path": "./src/app.py", "content": "x = 1\n", "extra": 1}, "bad-entry"],
            "commentary": "ignored",
        },
        allowed_keys={"summary", "files", "diagnosis", "addressed_findings"},
    )
    assert "commentary" not in norm_changes
    assert norm_changes["summary"] == "Added endpoint"
    assert norm_changes["diagnosis"] == "Root cause fixed"
    assert norm_changes["files"][0] == {"path": "src/app.py", "content": "x = 1\n"}
    assert norm_changes["files"][1] == "bad-entry"

    assert activities._normalize_review(None) is None
    norm_review = activities._normalize_review(
        {
            "status": " PASS ",
            "summary": "  Clean change  ",
            "findings": [{"location": "src/app.py", "issue": "Blocking bug"}],
            "advisories": ["  Consider caching  "],
            "criteria": [{"id": "AC-1", "result": "met"}],
            "extra": "ignored",
        }
    )
    assert "extra" not in norm_review
    assert norm_review["status"] == "passed"
    assert norm_review["summary"] == "Clean change"
    assert norm_review["findings"] == ["location: src/app.py | issue: Blocking bug"]
    assert norm_review["advisories"] == ["Consider caching"]
    assert norm_review["criteria"] == ["id: AC-1 | result: met"]
    # Non-empty findings still fail closed via Review status override in live_review
    assert activities._REVIEW_STATUS_ALIASES["fail"] == "failed"


def test_unused_acceptance_test_path_and_test_author_hints(monkeypatch):
    # Python unused path and collision suffixing (_2, _3)
    existing = {
        "tests/test_acceptance_rename_task.py": "1",
        "tests/test_acceptance_rename_task_2.py": "2",
    }
    assert (
        activities._unused_acceptance_test_path(existing, {}, "Rename task!")
        == "tests/test_acceptance_rename_task_3.py"
    )
    # Empty title fallback + monorepo Node/TypeScript workspace_root
    assert (
        activities._unused_acceptance_test_path(
            {}, {"stack_adapter": "node-typescript", "workspace_root": "apps/api"}, "!!!"
        )
        == "apps/api/tests/acceptance_feature.test.ts"
    )

    seen_payloads = []
    monkeypatch.setattr(activities, "model_context", lambda *args: {})

    class CaptureModel:
        def complete(self, role, instructions, context):
            seen_payloads.append(context)
            return {
                "summary": "Independent acceptance checks",
                "files": [
                    {
                        "path": context["suggested_test_path"],
                        "content": "def test_rename_acceptance():\n    assert True\n",
                    }
                ],
            }, {"role": role}

    monkeypatch.setattr(activities, "Model", CaptureModel)
    out = activities.live_test_author.__wrapped__(
        {
            "context": {
                "files": {"tests/test_health.py": "base"},
                "criteria": [],
                "profile": {},
                "task_contract": "python-feature-v1",
                "title": "[Pilot 03] Rename a task",
            },
            "files": {"tests/test_health.py": "base", "tests/test_tasks.py": "unit"},
        }
    )
    payload = seen_payloads[0]
    assert payload["existing_paths"] == ["tests/test_health.py", "tests/test_tasks.py"]
    assert payload["immutable_test_paths"] == ["tests/test_health.py", "tests/test_tasks.py"]
    assert payload["suggested_test_path"] == "tests/test_acceptance_pilot_03_rename_a_task.py"
    assert payload["suggested_test_path"] in out["files"]

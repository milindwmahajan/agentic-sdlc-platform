import pytest
from sdlc_platform.live import activities
from sdlc_platform.live.sandbox import CodeCheckError


@pytest.fixture
def repair_setup(monkeypatch):
    context = {"profile": {}, "image": "image", "files": {"tests/test_health.py": "baseline"}}
    request = {
        "context": context,
        "files": {
            **context["files"],
            "tests/test_unit.py": "unit",
            "tests/test_acceptance.py": "independent",
            "src/task_tracker/main.py": "bad",
        },
        "protected_tests": ["tests/test_acceptance.py"],
        "failures": [{"code": "invalid-syntax"}],
    }
    monkeypatch.setattr(activities, "profile", dict)
    monkeypatch.setattr(activities, "image_id", lambda: "image")
    monkeypatch.setattr(activities, "model_context", lambda *a: {})

    class GitHub:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

        def fresh(self, context):
            pass

    monkeypatch.setattr(activities, "GitHub", GitHub)
    output = {
        "diagnosis": "Fix the incorrect implementation at the reported failure location.",
        "addressed_findings": ["F-1"],
        "summary": "Fix",
        "files": [{"path": "src/task_tracker/main.py", "content": "fixed"}],
    }

    class Model:
        def complete(self, *a):
            return output, {"role": "implementer"}

    monkeypatch.setattr(activities, "Model", Model)
    return request, output


@pytest.mark.parametrize(
    "path", ["tests/test_health.py", "tests/test_acceptance.py", "tests/test_unowned.py", "pyproject.toml"]
)
def test_repair_cannot_change_protected_files(repair_setup, path):
    request, output = repair_setup
    output["files"][0]["path"] = path
    result = activities.live_repair.__wrapped__(request)
    assert "error" in result and "files" not in result
    assert result["usage"]["role"] == "implementer"


def test_repair_preserves_independent_and_original_tests(repair_setup):
    request, _ = repair_setup
    result = activities.live_repair.__wrapped__(request)
    assert result["files"]["tests/test_health.py"] == "baseline"
    assert result["files"]["tests/test_acceptance.py"] == "independent"
    assert result["files"]["src/task_tracker/main.py"] == "fixed"


def test_preflight_returns_actionable_failure_without_model_call(repair_setup, monkeypatch):
    request, _ = repair_setup
    issues = [{"code": "invalid-syntax", "path": "src/task_tracker/main.py", "line": 153, "column": 30}]

    def invalid(*a, **k):
        raise CodeCheckError(issues, {**request["files"], "src/task_tracker/main.py": "formatted"})

    monkeypatch.setattr(activities, "verify", invalid)
    result = activities.live_preflight.__wrapped__(request)
    assert result["issues"] == issues
    assert result["files"]["src/task_tracker/main.py"] == "formatted"


def test_feedback_points_to_exact_line_and_explains_fastapi_metadata():
    source = "def endpoint(body: Request = Body(...)):\n    pass\n"
    feedback = activities.repair_feedback(
        [{"code": "B008", "path": "src/task_tracker/main.py", "line": 1}],
        {"src/task_tracker/main.py": source},
    )[0]
    assert feedback["source_excerpt"][0] == {"line": 1, "text": source.splitlines()[0]}
    assert feedback["finding_id"] == "F-1"
    assert "Annotated" in feedback["guidance"]


def test_repair_cannot_suppress_lint_instead_of_fixing_it(repair_setup):
    request, output = repair_setup
    output["files"][0]["content"] = "bad = call()  # noqa: B008\n"
    assert "error" in activities.live_repair.__wrapped__(request)


def test_serialization_feedback_preserves_validation_exceptions():
    feedback = activities.repair_feedback(
        [{"kind": "unit_tests", "summary": "TypeError: Object of type ValueError is not JSON serializable"}],
        {},
    )[0]
    assert "response serialization" in feedback["root_cause_hint"]
    assert "jsonable_encoder" in feedback["root_cause_hint"]


def test_repair_cannot_replace_exception_with_literal(repair_setup):
    request, output = repair_setup
    output["files"][0]["content"] = 'def validate():\n    raise "invalid title"\n'
    assert "error" in activities.live_repair.__wrapped__(request)


def test_repair_requires_each_finding_to_be_accounted_for(repair_setup):
    request, output = repair_setup
    output["addressed_findings"] = ["F-2"]
    assert "error" in activities.live_repair.__wrapped__(request)


def test_concurrent_failure_feedback_checks_lifecycle_and_strict_assertions():
    feedback = activities.repair_feedback(
        [{"kind": "unit_tests", "summary": "test_concurrent_capacity_limit: with TestClient(app) as c"}], {}
    )[0]
    guidance = feedback["lifecycle_check"]
    assert "one application lifespan" in guidance
    assert "exactly one HTTP 201" in guidance and "19 HTTP 503" in guidance
    assert "all futures" in guidance
    assert "tautological" in guidance


@pytest.mark.parametrize(
    ("focus", "supported", "expected"),
    [
        ("unit_tests", True, "unit_tests"),
        ("regression_tests", True, "regression_tests"),
        ("unit_tests", False, None),
        ("lint", True, None),
    ],
)
def test_repair_test_activity_uses_only_supported_focused_checks(
    repair_setup, monkeypatch, focus, supported, expected
):
    request, _ = repair_setup
    calls = []
    collected = []

    def verify(*args, **kwargs):
        calls.append(kwargs)
        return [{"kind": expected or "unit_tests", "status": "passed", "tests": 1}]

    monkeypatch.setattr(activities, "supports_repair_focus", lambda image: supported)
    monkeypatch.setattr(activities, "verify", verify)
    monkeypatch.setattr(activities, "new_tests_collected", lambda *_: collected.append(True) or True)
    result = activities.live_tests.__wrapped__(
        {**request, "candidate": "unsealed-preflight", "repair_focus": focus}
    )
    assert calls == ([{"focus": expected}] if expected else [{}])
    assert result.get("focused", False) == bool(expected)
    assert bool(collected) == (expected != "regression_tests")


def test_broker_focus_is_opt_in_and_preserves_evidence_scope(monkeypatch):
    import json
    from types import SimpleNamespace

    from sdlc_platform import operations
    from sdlc_platform.live import sandbox

    image = "sha256:" + "a" * 64
    calls = []

    def docker(*args, **kwargs):
        calls.append(args)
        return SimpleNamespace(stdout="1\n" if "--format" in args else image, returncode=0)

    monkeypatch.setattr(sandbox, "profile", lambda: {"baseline_tests": 1})
    monkeypatch.setattr(sandbox, "image_id", lambda: image)
    monkeypatch.setattr(sandbox, "docker", docker)
    monkeypatch.setattr(operations, "require_disk", lambda: None)
    assert sandbox.supports_repair_focus(image)
    good = {"kind": "unit_tests", "status": "passed", "tests": 1}
    monkeypatch.setattr(sandbox, "execute", lambda _: (0, json.dumps([good]).encode()))
    assert sandbox.verify({"a.py": ""}, {}, "check", focus="unit_tests") == [
        {**good, "candidate": "check", "image": image}
    ]
    assert any(args[0] == "create" and args[-1] == "unit_tests" for args in calls)
    with pytest.raises(activities.GateError, match="evidence incomplete"):
        sandbox.verify({"a.py": ""}, {}, "check", focus="regression_tests")
    with pytest.raises(activities.GateError, match="Unsupported focused"):
        sandbox.verify({}, {}, "check", focus="lint")


@pytest.mark.parametrize(
    ("patch", "focused", "expected_repairs", "calls"),
    [
        (True, True, 1, ["full", "unit_tests"]),
        (True, False, 1, ["full", "unit_tests"]),
        (False, False, 3, ["full", "full", "full", "full"]),
    ],
)
def test_verification_replay_stops_before_spending_again_only_when_patch_is_active(
    monkeypatch, patch, focused, expected_repairs, calls
):
    import asyncio

    from sdlc_platform.live import workflow

    live = workflow.LiveWorkflow()
    live.s = {"cycle": 0}
    tests_run = []
    stages = []

    async def operation(name, value, **_):
        if name == "live_preflight":
            return {"files": value["files"], "issues": []}
        if name == "live_repair":
            return {"files": value["files"]}
        tests_run.append(value.get("repair_focus", "full"))
        return {
            "focused": focused and bool(value.get("repair_focus")),
            "evidence": [
                {
                    "kind": "unit_tests",
                    "status": "failed",
                    "summary": "FAILED tests/test_api.py::test_get - incorrect status",
                }
            ],
        }

    async def step(state, message):
        stages.append((state, message))

    monkeypatch.setattr(workflow.workflow, "patched", lambda key: patch or key == "repair-budget-v2")
    monkeypatch.setattr(live, "operation", operation)
    monkeypatch.setattr(live, "step", step)
    with pytest.raises(workflow.StopRun):
        asyncio.run(live.checked_candidate({}, {"src/app.py": "unchanged"}, []))
    assert live.s["cycle"] == expected_repairs
    assert tests_run == calls
    assert stages[-1][0] == "needs_attention"
    assert ("unchanged inputs" in stages[-1][1]) == patch


@pytest.mark.parametrize("regression", [False, True])
def test_successful_focus_runs_full_suite_before_advancing(monkeypatch, regression):
    import asyncio

    from sdlc_platform.live import workflow

    live = workflow.LiveWorkflow()
    live.s = {"cycle": 2 if regression else 0}
    tests_run = []

    async def operation(name, value, **_):
        if name == "live_preflight":
            return {"files": value["files"], "issues": []}
        if name == "live_repair":
            return {"files": {"src/app.py": "fixed"}}
        focus = value.get("repair_focus")
        tests_run.append(focus)
        if regression and len(tests_run) == 3:
            return {"evidence": [{"kind": "regression_tests", "status": "failed"}]}
        return {
            "focused": bool(focus),
            "evidence": [
                {
                    "kind": "unit_tests",
                    "status": "passed" if len(tests_run) > 1 else "failed",
                    "summary": "FAILED tests/test_api.py::test_get - incorrect status",
                }
            ],
        }

    async def step(*_):
        pass

    monkeypatch.setattr(workflow.workflow, "patched", lambda _: True)
    monkeypatch.setattr(live, "operation", operation)
    monkeypatch.setattr(live, "step", step)
    result = live.checked_candidate({}, {"src/app.py": "initial"}, [])
    if regression:
        with pytest.raises(workflow.StopRun):
            asyncio.run(result)
        assert live.s["verification_failures"] == [{"kind": "regression_tests", "status": "failed"}]
    else:
        assert asyncio.run(result) == {"src/app.py": "fixed"}
    assert tests_run == [None, "unit_tests", None]


def test_checked_candidate_attaches_observed_test_results(repair_setup, monkeypatch):
    request, _ = repair_setup
    request["context"]["criteria"] = ["capacity"]
    request.update(candidate="sha", independent_tests=request["protected_tests"])
    unit = {
        "kind": "unit_tests",
        "candidate": "sha",
        "status": "passed",
        "tests": 1,
        "criterion_cases": [
            {"module": "tests.test_acceptance", "test": "test_ac1_capacity", "status": "passed"}
        ],
    }
    monkeypatch.setattr(activities, "verify", lambda *args: [unit])
    monkeypatch.setattr(activities, "new_tests_collected", lambda *args: True)
    assert activities.live_tests.__wrapped__(request)["evidence"][0]["criterion_shadow_pass"]


@pytest.mark.parametrize(
    "path,anchor,allowed",
    [
        ("src/task_tracker/main.py", "bad", True),
        ("tests/test_health.py", "baseline", False),
        ("tests/test_acceptance.py", "independent", False),
        ("src/task_tracker/main.py", "absent", False),
    ],
)
def test_exact_repairs_use_current_candidate_and_respect_immutable_tests(
    repair_setup, monkeypatch, path, anchor, allowed
):
    request, output = repair_setup
    request["context"]["model_config"] = {"max_context_bytes": 20000}
    monkeypatch.setattr(activities, "model_context", lambda ctx, files: {"source": files})
    output["files"] = []
    output["edits"] = [{"path": path, "find": anchor, "replace": "fixed"}]
    result = activities.live_repair.__wrapped__(request)
    if allowed:
        assert result["files"][path] == "fixed"
        assert result["addressed_findings"] == ["F-1"]
        assert request["files"][path] == "bad"
    else:
        assert "error" in result and "files" not in result


def test_empty_repair_is_invalid():
    from pydantic import ValidationError
    from sdlc_platform.live.policy import RepairProposal

    proposal = RepairProposal(
        summary="missing", diagnosis="The candidate needs a change.", addressed_findings=["F-1"]
    )
    with pytest.raises(ValidationError):
        proposal.expand({})


def test_unchanged_repair_is_rejected_and_accounted(repair_setup):
    request, output = repair_setup
    output["files"][0]["content"] = "bad"
    result = activities.live_repair.__wrapped__(request)
    assert "no change" in result["error"] and result["usage"]["role"] == "implementer"


def test_developer_can_repair_own_acceptance_named_fixture(repair_setup, monkeypatch):
    request, output = repair_setup
    path = "tests/test_acceptance_lookup.py"
    broken = "@pytest.fixture\n def client():\n    yield app\n"
    request["files"][path] = broken
    request["failures"] = [{"path": path, "code": "invalid-syntax", "line": 2}]
    output["files"] = [{"path": path, "content": broken.replace(" def", "def")}]

    def complete(role, instructions, payload):
        assert sorted(payload["developer_test_paths"]) == [path, "tests/test_unit.py"]
        assert payload["protected_tests"] == ["tests/test_acceptance.py"]
        return output, {"role": role}

    monkeypatch.setattr(activities, "_activity_completion", complete)
    result = activities.live_repair.__wrapped__(request)
    assert result["files"][path] == output["files"][0]["content"]
    output["files"] = []
    result = activities.live_repair.__wrapped__(request)
    assert "no edit" in result["error"].lower() and path in result["error"]

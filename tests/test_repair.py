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


@pytest.mark.parametrize("path", ["tests/test_health.py", "tests/test_acceptance.py", "pyproject.toml"])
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

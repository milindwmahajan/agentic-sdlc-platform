import pytest
from sdlc_platform.live import activities


@pytest.mark.parametrize(
    "value", [{}, {"summary": "No tests", "files": [{"path": "src/task_tracker/main.py", "content": "pass"}]}]
)
def test_rejected_implementation_retains_completed_usage(monkeypatch, value):
    class FakeModel:
        def complete(self, *args):
            return value, {"role": "implementer", "usage": {"total_tokens": 60}}

    class GitHub:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def fresh(self, context):
            pass

    monkeypatch.setattr(activities, "Model", FakeModel)
    monkeypatch.setattr(activities, "GitHub", GitHub)
    monkeypatch.setattr(activities, "model_context", lambda *args: {})
    monkeypatch.setattr(activities, "profile", dict)
    monkeypatch.setattr(activities, "image_id", lambda: "image")
    result = activities.live_implement.__wrapped__({"files": {}, "profile": {}, "image": "image"})
    if not value:
        assert result["schema_feedback"] == "summary (missing), files (missing)"
    else:
        assert "schema_feedback" not in result
    assert result["error"]
    assert result["usage"]["usage"]["total_tokens"] == 60
    assert "files" not in result


@pytest.mark.parametrize(
    "kind,source,accepted",
    [
        ("runtime", None, False),
        ("runtime", "pass", False),
        ("runtime", "value = 2", True),
        ("tests", None, True),
        ("documentation", None, True),
        ("verification", None, True),
    ],
)
def test_runtime_plan_needs_an_actual_application_diff(monkeypatch, kind, source, accepted):
    from unittest.mock import MagicMock

    path = "src/task_tracker/main.py"
    files = [{"path": "tests/test_example.py", "content": "def test_example(): pass"}]
    if source:
        files.append({"path": path, "content": source})
    monkeypatch.setattr(activities, "GitHub", MagicMock())
    monkeypatch.setattr(activities, "profile", dict)
    monkeypatch.setattr(activities, "image_id", lambda: "image")
    monkeypatch.setattr(activities, "model_context", lambda ctx: {})
    monkeypatch.setattr(
        activities,
        "_activity_completion",
        lambda *args: ({"summary": "plan", "files": files}, {"role": "implementer"}),
    )
    ctx = {"files": {path: "pass"}, "profile": {}, "image": "image", "plan": {"change_kind": kind}}
    result = activities.live_implement.__wrapped__(ctx)
    assert ("files" in result) == accepted
    if not accepted:
        assert result["stop_code"] == "missing_runtime_change" and result["schema_feedback"]
        assert result["usage"]["role"] == "implementer"

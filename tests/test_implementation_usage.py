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
    assert result["error"]
    assert result["usage"]["usage"]["total_tokens"] == 60
    assert "files" not in result

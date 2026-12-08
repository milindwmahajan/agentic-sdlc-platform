import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from pydantic import ValidationError
from sdlc_platform.live import diagnostics
from sdlc_platform.live.activities import guarded
from sdlc_platform.live.policy import Changes
from temporalio.exceptions import ApplicationError
from temporalio.testing import ActivityEnvironment


@pytest.fixture
def records(monkeypatch):
    captured = []
    monkeypatch.setattr(diagnostics, "_sink", captured.append)
    return captured


def test_failed_activity_has_reference_and_safe_stack(records, caplog):
    @guarded
    def broken(request):
        raise ValueError("sk-secret TOKEN private source")

    with pytest.raises(ApplicationError) as error:
        ActivityEnvironment().run(broken, {"token": "sk-secret"})
    failure = next(r for r in records if r["event"] == "stage_failed")
    assert failure["exception_type"] == "ValueError"
    assert failure["frames"][-1]["function"] == "broken"
    assert failure["diagnostic_id"] in str(error.value)
    assert failure["attempt"] == 1
    assert "sk-secret" not in json.dumps(records) + caplog.text + str(error.value)


def test_validation_does_not_log_input_or_untrusted_field_names(records):
    token = diagnostics.begin(run_id="test")
    try:
        try:
            Changes.model_validate(
                {"summary": "private source", "files": [{"path": "token", "content": None}]}
            )
        except ValidationError as error:
            diagnostics.failure(error)
        diagnostics.emit("example", prompt="SECRET", input_tokens="SECRET")
    finally:
        diagnostics.end(token)
    assert records[0]["validation"][0]["location"] == ["files", 0, "content"]
    assert "private source" not in json.dumps(records)
    assert "SECRET" not in json.dumps(records)


def test_concurrent_activity_context_is_isolated(records):
    def work(run):
        token = diagnostics.begin(run_id=run)
        try:
            diagnostics.emit("started")
            diagnostics.emit("completed")
        finally:
            diagnostics.end(token)

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(work, ["run-a", "run-b"]))
    refs = {r["run_id"]: r["diagnostic_id"] for r in records}
    assert refs["run-a"] != refs["run-b"]
    assert all(r["diagnostic_id"] == refs[r["run_id"]] for r in records)
    assert diagnostics._context.get() is None


def test_storage_failure_does_not_repeat_or_fail_operation(monkeypatch, caplog):
    def unavailable(record):
        raise RuntimeError("password must not leak")

    monkeypatch.setattr(diagnostics, "_sink", unavailable)
    token = diagnostics.begin(run_id="test")
    try:
        diagnostics.emit("model_completed")
    finally:
        diagnostics.end(token)
    assert "diagnostic_storage_failed" in caplog.text
    assert "password" not in caplog.text

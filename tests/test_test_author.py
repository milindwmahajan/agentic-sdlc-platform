"""Exercise the actual activity validation path without provider billing or Docker."""

import pytest
from sdlc_platform.live import activities


@pytest.fixture
def harness(monkeypatch):
    usage = {"role": "test_author", "usage": {"total_tokens": 20}}
    request = {
        "context": {"files": {"tests/test_health.py": "baseline"}, "criteria": []},
        "files": {"tests/test_health.py": "baseline", "tests/test_unit.py": "implementation test"},
    }
    monkeypatch.setattr(activities, "model_context", lambda *args: {})

    output = {}

    class FakeModel:
        def complete(self, role, instructions, context):
            assert "output_schema" in context
            return output, usage

    monkeypatch.setattr(activities, "Model", FakeModel)
    output.update(
        {
            "summary": "Independent checks",
            "files": [
                {"path": "tests/test_acceptance_task.py", "content": "def test_task():\n    assert True\n"}
            ],
        }
    )
    return request, usage, output


def test_invalid_response_is_redacted_and_usage_preserved(harness, monkeypatch):
    request, usage, output = harness
    output.update(summary="private source marker", files=[])
    monkeypatch.setattr(activities, "verify", lambda *a, **k: pytest.fail("must not execute"))
    result = activities.live_test_author.__wrapped__(request)
    assert result["usage"] == usage
    assert result["error"] == "Test-agent response schema rejected: too_short"
    assert "private source" not in result["error"]


def test_existing_implementation_tests_remain_immutable(harness, monkeypatch):
    request, usage, output = harness
    output["files"][0]["path"] = "tests/test_unit.py"
    monkeypatch.setattr(activities, "verify", lambda *a, **k: pytest.fail("must not execute"))
    result = activities.live_test_author.__wrapped__(request)
    assert result["usage"] == usage
    assert "file policy rejected" in result["error"]


def test_valid_generated_tests_are_returned_for_separate_preflight(harness, monkeypatch):
    request, usage, _output = harness
    monkeypatch.setattr(activities, "verify", lambda files, *a, **k: files)
    result = activities.live_test_author.__wrapped__(request)
    assert result["usage"] == usage
    assert result["files"]["tests/test_unit.py"] == "implementation test"
    assert "tests/test_acceptance_task.py" in result["files"]


def test_contradictory_expectation_stops_before_application_repair(harness):
    request, usage, output = harness
    request["context"]["criteria"] = ["Trim leading/trailing whitespace, preserve internal whitespace."]
    output["files"][0]["content"] = (
        "def test_title():\n"
        '    r = client.post("/tasks", json={"title": " A "})\n'
        '    assert r.json()["title"] == " A "\n'
    )
    result = activities.live_test_author.__wrapped__(request)
    assert result["usage"] == usage
    assert "Acceptance contract contradiction" in result["error"]
    assert "files" not in result


def test_documentation_contract_is_injected_and_cannot_be_overwritten(harness):
    request, usage, output = harness
    result = activities.live_test_author.__wrapped__(request)
    path = "tests/test_acceptance_documentation_contract.py"
    assert "test_task_openapi_contract" in result["files"][path]
    output["files"][0]["path"] = path
    result = activities.live_test_author.__wrapped__(request)
    assert "immutable" in result["error"]
    assert result["usage"] == usage


def test_unrelated_task_has_no_injected_task_contract(harness, monkeypatch):
    from sdlc_platform.live.task_contracts import GENERIC

    request, usage, output = harness
    request["context"]["task_contract"] = GENERIC
    seen = []

    class Model:
        def complete(self, role, instructions, context):
            seen.append(instructions)
            return output, usage

    monkeypatch.setattr(activities, "Model", Model)
    result = activities.live_test_author.__wrapped__(request)
    assert "tests/test_acceptance_documentation_contract.py" not in result["files"]
    assert "AC-8" not in seen[0]
    assert "OpenAPI 201/422/503" not in seen[0]
    assert "every acceptance criterion" in seen[0]

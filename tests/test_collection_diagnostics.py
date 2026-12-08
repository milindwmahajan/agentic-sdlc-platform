from sdlc_platform.live import activities


def test_collection_failure_preserves_traceback_and_blocks_publication(monkeypatch):
    original = "ERROR collecting test_health.py: TypeError: unsupported validator argument"
    monkeypatch.setattr(activities, "image_id", lambda: "image")
    monkeypatch.setattr(
        activities,
        "verify",
        lambda *a: [
            {
                "kind": "unit_tests",
                "status": "failed",
                "summary": original,
                "tests": 1,
                "errors": 1,
                "test_modules": [""],
            }
        ],
    )
    result = activities.live_tests.__wrapped__(
        {
            "context": {"image": "image", "files": {}},
            "files": {"tests/test_new.py": "pass"},
            "candidate": "candidate",
        }
    )
    evidence = result["evidence"][0]
    assert evidence["status"] == "failed"
    assert original in evidence["summary"]
    assert "collected no tests" in evidence["summary"]


def test_repair_feedback_explains_full_pydantic_migration():
    findings = activities.repair_feedback(
        [
            {"kind": "regression_tests", "summary": "root_validator requires skip_on_failure=True"},
        ],
        {},
    )
    assert "not supported by model_validator" in findings[0]["dependency_hint"]
    assert "returning self" in findings[0]["dependency_hint"]


def test_json_transport_failure_is_not_misdiagnosed_as_server_serialization():
    findings = activities.repair_feedback(
        [
            {"kind": "unit_tests", "summary": "TypeError: Object of type object is not JSON serializable"},
        ],
        {},
    )
    assert "never reaches the API" in findings[0]["root_cause_hint"]
    assert "response serialization failure" not in findings[0]["root_cause_hint"]


def test_fixture_call_failure_preserves_concurrency_checks():
    findings = activities.repair_feedback(
        [
            {"kind": "unit_tests", "summary": "TypeError: 'TestClient' object is not callable"},
        ],
        {},
    )
    assert "client.post" in findings[0]["fixture_hint"]
    assert "exact success/rejection counts" in findings[0]["fixture_hint"]

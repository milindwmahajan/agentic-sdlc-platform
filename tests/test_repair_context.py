from sdlc_platform.live.activities import repair_feedback
from sdlc_platform.live.repair_context import candidate_hazards


def test_imported_object_rebinding_is_flagged_but_in_place_reset_is_not():
    files = {
        "src/task_tracker/main.py": "STORE = {}\ndef reset():\n    global STORE\n    STORE = {}\n",
        "tests/test_store.py": "from task_tracker.main import STORE\n",
    }
    findings = candidate_hazards(files)
    assert len(findings) == 1
    assert findings[0]["code"] == "rebound-imported-state"
    assert findings[0]["line"] == 4
    files["src/task_tracker/main.py"] = "STORE = {}\ndef reset():\n    STORE.clear()\n"
    assert candidate_hazards(files) == []


def test_surrogate_pairs_are_distinguished_from_valid_emoji():
    assert (
        candidate_hazards({"tests/test_unicode.py": r'title = "\ud83d\ude80"'})[0]["code"]
        == "surrogate-test-literal"
    )
    assert candidate_hazards({"tests/test_unicode.py": r'title = "\U0001F680"'}) == []


def test_failed_tests_get_individual_finding_ids_not_one_suite_id():
    report = [
        {
            "kind": "unit_tests",
            "summary": "FAILED tests/test_x.py::test_a - mismatch\nFAILED tests/test_x.py::test_b - mismatch",
        }
    ]
    findings = repair_feedback(report, {})
    assert [f["finding_id"] for f in findings] == ["F-1", "F-2"]
    assert [f["test_nodeid"] for f in findings] == ["tests/test_x.py::test_a", "tests/test_x.py::test_b"]
    assert all("traceback" in f["summary"] for f in findings)

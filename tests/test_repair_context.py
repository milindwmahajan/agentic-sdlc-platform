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


def test_stall_requires_the_same_lint_rule_location_and_unchanged_files():
    from sdlc_platform.live.repair_context import stalled_repair

    lint = {"code": "F821", "path": "src/app.py", "line": 3, "column": 4}
    files = {"src/app.py": "unchanged", "README.md": "before"}
    assert stalled_repair([lint], [lint], files, {**files, "README.md": "after"})
    assert not stalled_repair([lint], [lint], files, {**files, "src/app.py": "changed"})
    assert not stalled_repair([lint], [{**lint, "line": 4}], files, files)
    assert not stalled_repair([lint], [lint, lint], files, files)


def test_sandbox_stall_ignores_timing_but_preserves_evidence_of_progress():
    from sdlc_platform.live.repair_context import stalled_repair

    first = {
        "kind": "unit_tests",
        "summary": "FAILED tests/test_api.py::test_get - expected 200\n1 failed in 0.12s",
    }
    repeat = {**first, "summary": "FAILED tests/test_api.py::test_get - expected 200\n1 failed in 0.10s"}
    other = {**first, "summary": "FAILED tests/test_api.py::test_list - expected 200"}
    unknown = {**first, "summary": "Execution interrupted"}
    files = {"src/app.py": "unchanged", "tests/test_api.py": "test"}
    assert stalled_repair([first], [repeat], files, files)
    assert not stalled_repair([first], [repeat], files, {**files, "src/app.py": "changed"})
    assert not stalled_repair([first], [other], files, files)
    assert not stalled_repair([{**first, "tests": 1}], [{**repeat, "tests": 2}], files, files)
    assert not stalled_repair([first], [unknown], files, files)
    assert not stalled_repair([unknown], [unknown], files, files)


def test_feedback_reports_failed_test_and_collection_case_names():
    from sdlc_platform.live.activities import repair_feedback

    findings = repair_feedback(
        [
            {
                "kind": "unit_tests",
                "summary": "FAILED tests/test_api.py::test_get[empty label] - AssertionError\n"
                "ERROR tests/test_config.py - ModuleNotFoundError\n"
                "FAILED tests/test_api.py::test_get[empty label] - AssertionError",
            }
        ],
        {},
    )
    assert [(f["test_outcome"], f["test_nodeid"]) for f in findings] == [
        ("FAILED", "tests/test_api.py::test_get[empty label]"),
        ("ERROR", "tests/test_config.py"),
    ]

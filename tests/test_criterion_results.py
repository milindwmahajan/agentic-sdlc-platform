from sdlc_platform.live.criterion_results import annotate, pilot_eligible


def test_only_independent_executed_tests_on_exact_candidate_count():
    request = {
        "context": {"criteria": ["works"], "files": {"tests/test_original.py": ""}},
        "candidate": "sha",
        "independent_tests": ["tests/test_new.py", "tests/test_original.py"],
    }
    for name, module, result, expected in [
        ("test_ac1_ok", "tests.test_new", "passed", "passed"),
        ("test_ac1_ok", "tests.test_new", "failed", "failed"),
        ("test_ac1_ok", "tests.test_new", "skipped", "skipped"),
        ("test_ac1_ok", "tests.test_new", "unknown", "unverified"),
        ("test_ac1_ok", "tests.test_original", "passed", "missing"),
        ("test_ac10_other", "tests.test_new", "passed", "missing"),
    ]:
        unit = {
            "kind": "unit_tests",
            "status": "passed",
            "candidate": "sha",
            "criterion_cases": [{"module": module, "test": name, "status": result}],
        }
        evidence = [{"kind": "lint"}, unit]
        annotate(request, evidence)
        assert unit["criteria_results"][0]["status"] == expected
        assert pilot_eligible(evidence, "sha", 1) == (expected == "passed")
        assert not pilot_eligible(evidence, "changed", 1)
        assert not pilot_eligible(evidence, "sha", 2)

import pytest
from sdlc_platform.live.policy import (
    GateError,
    RepairChanges,
    acceptance_repair_failures,
    validate_acceptance_repair,
)

PATH = "tests/test_acceptance_example.py"
BEFORE = 'def test_example():\n    unused = client()\n    assert "capacity" in typo\n'
ISSUES = [
    {"code": "F841", "path": PATH, "line": 2, "column": 5},
    {"code": "F821", "path": PATH, "line": 3, "column": 26},
]


def change(content, path=PATH):
    return RepairChanges(
        summary="Fix lint",
        diagnosis="Correct the unused binding and undefined identifier.",
        addressed_findings=["F-1", "F-2"],
        files=[{"path": path, "content": content}],
    )


def test_routing_only_explicit_findings_in_acceptance_files():
    failures = [*ISSUES, {"code": "F821", "path": "src/task_tracker/main.py"}, {"kind": "unit_tests"}]
    assert acceptance_repair_failures(failures, [PATH]) == ISSUES
    assert acceptance_repair_failures([{"kind": "unit_tests"}], [PATH]) == []


def test_permitted_repairs_preserve_call_and_assertion_structure():
    validate_acceptance_repair(
        {PATH: BEFORE}, change(BEFORE.replace("unused = ", "").replace("typo", "description")), {PATH}, ISSUES
    )


@pytest.mark.parametrize(
    "content",
    [
        "def test_example():\n    client()\n    assert True\n",
        "def test_example():\n    client()\n",
        'def test_example():\n    return\n    assert "capacity" in description\n',
        'def test_example():\n    client()\n    assert "anything" in description\n',
        'def test_example():\n    client()\n    assert "capacity" in description  # noqa\n',
    ],
)
def test_test_author_cannot_weaken_assertions_or_suppress_checks(content):
    with pytest.raises(GateError):
        validate_acceptance_repair({PATH: BEFORE}, change(content), {PATH}, ISSUES)


def test_test_author_cannot_edit_application_or_other_tests():
    for path in ["src/task_tracker/main.py", "tests/test_health.py", "tests/test_developer.py"]:
        with pytest.raises(GateError):
            validate_acceptance_repair({PATH: BEFORE}, change("pass", path), {PATH}, ISSUES)

import pytest
from sdlc_platform.live.acceptance_contract import validate_title_examples
from sdlc_platform.live.policy import Changes, GateError

CRITERIA = ["Trim leading/trailing whitespace, preserve internal whitespace."]


def change(title, expected):
    return Changes(
        summary="Acceptance examples",
        files=[
            {
                "path": "tests/test_acceptance_title.py",
                "content": (
                    "def test_title():\n"
                    f"    title = {title!r}\n"
                    '    r = client.post("/tasks", json={"title": title})\n'
                    "    assert r.status_code == 201\n"
                    f'    assert r.json()["title"] == {expected!r}\n'
                ),
            }
        ],
    )


@pytest.mark.parametrize(
    "title,expected",
    [
        ("\t\n ABC DEF  \n", "ABC DEF  \n"),
        (" A\t\nB ", "AB"),
        (" 🚀 ", "different"),
    ],
)
def test_rejects_provable_title_contract_contradictions(title, expected):
    with pytest.raises(GateError, match="Acceptance contract contradiction"):
        validate_title_examples(change(title, expected), CRITERIA)


@pytest.mark.parametrize("title", ["\t\n ABC DEF  \n", " A\t\nB ", " 🚀 ", "x" * 120])
def test_accepts_correct_outer_trim_and_internal_preservation(title):
    validate_title_examples(change(title, title.strip()), CRITERIA)


def test_does_not_impose_trim_rule_without_approved_requirement():
    validate_title_examples(change(" A ", " A "), ["Preserve input exactly."])


def test_does_not_guess_values_across_control_flow():
    changes = change(" A ", "something else")
    changes.files[0].content = changes.files[0].content.replace(
        "    assert r.status_code", "    if flag:\n        r = other_response\n    assert r.status_code"
    )
    validate_title_examples(changes, CRITERIA)


def test_dashboard_outer_whitespace_wording_activates_gate():
    with pytest.raises(GateError, match="Acceptance contract contradiction"):
        validate_title_examples(
            change(" A ", " A "),
            [
                (
                    "Accept exactly one string title, trim outer whitespace, preserve internal whitespace, "
                    "and require 1–120 Unicode code points"
                )
            ],
        )

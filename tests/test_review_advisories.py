import pytest
from sdlc_platform.live import activities


@pytest.mark.parametrize(
    "findings,advisories,expected",
    [
        ([], ["Optional public-deployment hardening"], "passed"),
        (["Validation accepts invalid input"], [], "failed"),
        (["Validation accepts invalid input"], ["Improve comments"], "failed"),
    ],
)
def test_only_blocking_findings_prevent_a_pass(monkeypatch, findings, advisories, expected):
    class FakeModel:
        def complete(self, role, instructions, context):
            assert "output_schema" in context
            return {
                "status": "passed",
                "summary": "Review complete",
                "findings": findings,
                "advisories": advisories,
                "criteria": ["Criterion assessed"],
            }, {}

    monkeypatch.setattr(activities, "Model", FakeModel)
    monkeypatch.setattr(activities, "model_context", lambda *args: {})
    result = activities.live_review.__wrapped__(
        {
            "kind": "security_review",
            "context": {"files": {}, "criteria": ["criterion"]},
            "files": {},
            "candidate": "reviewed-sha",
        }
    )
    assert result["evidence"]["status"] == expected
    assert result["evidence"]["findings"] == findings
    assert result["evidence"]["advisories"] == advisories
    assert result["evidence"]["candidate"] == "reviewed-sha"


@pytest.mark.parametrize(
    "result", [{}, {"status": "passed", "summary": "Done", "findings": [], "criteria": []}]
)
def test_invalid_review_retains_usage_and_cannot_pass(monkeypatch, result):
    class FakeModel:
        def complete(self, *args):
            return result, {"role": "security_review", "usage": {"total_tokens": 50}}

    monkeypatch.setattr(activities, "Model", FakeModel)
    monkeypatch.setattr(activities, "model_context", lambda *args: {})
    answer = activities.live_review.__wrapped__(
        {
            "kind": "security_review",
            "context": {"files": {}, "criteria": ["Required"]},
            "files": {},
            "candidate": "sha",
        }
    )
    assert answer["evidence"]["status"] == "inconclusive"
    assert answer["evidence"]["candidate"] == "sha"
    assert answer["usage"]["usage"]["total_tokens"] == 50


def test_final_gate_rejects_contradictory_passing_evidence():
    from copy import deepcopy

    from sdlc_platform.live.policy import verify_evidence

    valid = [
        {"kind": kind, "status": "passed", "candidate": "sha", "tests": 4}
        for kind in ["lint", "unit_tests", "regression_tests", "code_review", "security_review"]
    ]
    assert verify_evidence(valid, "sha")
    for field, value in [("findings", ["Blocking defect"]), ("skipped", 1), ("errors", 1), ("failures", 1)]:
        bad = deepcopy(valid)
        bad[1][field] = value
        assert not verify_evidence(bad, "sha")

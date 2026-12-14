"""Small public reproductions of the five retained-history pilot cases."""

import json

import pytest

from sdlc_platform import retrieval
from sdlc_platform.live.activities import repair_feedback
from sdlc_platform.live.models import model_payload
from sdlc_platform.live.policy import GateError, SourceEdit, _expanded_files


@pytest.mark.parametrize(
    "ticket,count,targets",
    [
        ("T1", 9, ["main", "store"]),
        ("T2", 10, ["store"]),
        ("T3", 5, ["activity", "store"]),
        ("T4", 1, []),
        ("T5", 1, ["main", "store"]),
    ],
)
def test_planned_source_survives_final_serialization(monkeypatch, ticket, count, targets):
    base = {f"src/{name}.py": "# " + name * 900 for name in ("main", "activity", "store")}
    base["src/optional.py"] = "z" * 28000
    names = [f"src/{name}.py" for name in targets]
    ctx = dict(
        files=base,
        profile={"repository": "demo/sample"},
        base={"sha": "a" * 40},
        requirement=ticket,
        criteria=["keep ordering"],
        retrieval_enabled=True,
        plan={"steps": ["Update " + ", ".join(names)]},
    )
    monkeypatch.setattr(retrieval, "index", lambda *args: None)
    monkeypatch.setattr(
        retrieval, "search", lambda *args: [{"path": "src/main.py"}, {"path": "src/optional.py"}]
    )
    candidate = {**base, "tests/test_change.py": "# ✓"}
    if ticket in ("T4", "T5"):
        candidate["src/main.py"] += "# route"
    source, meta = retrieval.context_source(ctx, candidate)
    assert set(names) <= source.keys()
    report = {
        "kind": "unit_tests",
        "summary": "\n".join(f"FAILED tests/test_change.py::test_one[{i}]" for i in range(count)),
        "test_modules": ["a" * 2400],
        "criterion_cases": ["b" * 15000],
    }
    findings = repair_feedback([report], candidate)
    assert len(findings) == count
    assert all(
        f["report_index"] == 0 and "criterion_cases" not in f and "test_modules" not in f for f in findings
    )
    request = dict(source=source, retrieval=meta, verification_reports=[report], failures=findings)
    body = json.loads(model_payload(request, 40000))
    assert body["verification_reports"] == [report]
    assert set(names + ["tests/test_change.py"]) <= body["source"].keys()
    assert "src/optional.py" not in body["source"]
    with pytest.raises(GateError):
        model_payload(request, 1000)


def test_edited_file_limit_is_preserved():
    path = "src/main.py"
    edit = SourceEdit(path=path, find="X", replace="ok")
    assert len(_expanded_files([], [edit], {path: "X" + "a" * 59998})[0].content) == 60000
    with pytest.raises(GateError, match="size limit"):
        _expanded_files([], [edit], {path: "X" + "a" * 59999})


def test_more_than_thirty_nodes_do_not_disappear():
    reports = [
        dict(kind="unit_tests", summary="\n".join(f"FAILED tests/test_file.py::test_{i}" for i in range(n)))
        for n in (31, 9)
    ]
    result = repair_feedback(reports, {})
    assert len(result) == 40 and result[-1]["report_index"] == 1
    with pytest.raises(GateError, match="Too many"):
        repair_feedback(reports + [reports[-1]], {})

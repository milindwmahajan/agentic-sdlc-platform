import copy
import json

import pytest
from sdlc_platform import retrieval
from sdlc_platform.live import models
from sdlc_platform.live.policy import GateError


@pytest.mark.parametrize("sealed", [True, False])
def test_payload_preserves_required_sources_at_exact_utf8_boundary(monkeypatch, sealed):
    files = {"changed.py": "new", "pyproject.toml": "policy", "a": "一", "b": "🚀" * 15}
    baseline = files if sealed else {**files, "changed.py": "old"}
    hits = [{"path": p, "content": files[p]} for p in ["a", "changed.py", "b", "a"]]
    monkeypatch.setattr(retrieval, "index", lambda *args: None)
    monkeypatch.setattr(retrieval, "search", lambda *args: hits)
    source, meta = retrieval.context_source(
        {
            "files": baseline,
            "base": {"sha": "a" * 40},
            "retrieval_enabled": True,
            "requirement": "change",
            "criteria": ["x"],
            "retrieval_required_paths": ["changed.py"] if sealed else [],
        },
        files,
    )
    ctx = {
        "source": source,
        "retrieval": meta,
        "baseline_source": {"changed.py": "old"},
        "plan": 'quote "\n',
        "_model_config": {"private": True},
    }
    before = copy.deepcopy(ctx)
    full = models.model_payload(ctx, 10000)
    assert "_optional_paths" not in full and "_model_config" not in full
    size = len(full.encode())
    assert size > len(full)
    assert models.model_payload(ctx, size) == full
    smaller = json.loads(models.model_payload(ctx, size - 1))
    assert set(smaller["source"]) == {"changed.py", "pyproject.toml", "a"}
    assert all(h["path"] != "b" for h in smaller["retrieval"]["matches"])
    del smaller["source"]["a"]
    smaller["retrieval"]["matches"] = []
    minimum = len(json.dumps(smaller, ensure_ascii=False).encode())
    assert json.loads(models.model_payload(ctx, minimum)) == smaller
    with pytest.raises(GateError, match="split the ticket"):
        models.model_payload(ctx, minimum - 1)
    assert ctx == before


def test_oversized_legacy_payload_never_dispatches(monkeypatch):
    from sdlc_platform import operations

    monkeypatch.setattr(operations, "require_disk", lambda: None)
    monkeypatch.setattr(models, "credential", lambda *a, **kw: "dummy")
    monkeypatch.setattr(
        models,
        "configuration",
        lambda: {"max_context_bytes": 5, "roles": {"code_review": {"provider": "openai", "model": "test"}}},
    )
    monkeypatch.setattr(
        models.PROVIDERS["openai"], "generate", lambda *a: pytest.fail("Unexpected paid request")
    )
    with pytest.raises(GateError, match="approved limit"):
        models.Model().complete("code_review", "review", {"source": {"a": "required"}})


def test_advisory_context_can_never_block_an_otherwise_fitting_ticket():
    core = {"source": {"x": "original"}, "criteria": ["preserve"]}
    snapshot = {**core, "approved_epic_snapshot": {"siblings": ["🚀"]}}
    request = {**snapshot, "contract_review_hints": [{"path": "tests/test_example.py"}]}
    for expected in (snapshot, core):
        limit = len(json.dumps(expected, ensure_ascii=False).encode())
        assert json.loads(models.model_payload(request, limit)) == expected

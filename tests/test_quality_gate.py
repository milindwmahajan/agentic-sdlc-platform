import pytest
from sdlc_platform import operations
from sdlc_platform.live import models, policy


@pytest.mark.parametrize("field", ["source", "instructions", "configured"])
def test_private_inputs_never_reach_model_or_trace(monkeypatch, field):
    key = 'sample"credential-value'
    signature = "ghp_" + "a" * 36
    monkeypatch.setattr(operations, "require_disk", lambda: None)
    monkeypatch.setattr(models, "credential", lambda *a, **kw: key)
    monkeypatch.setattr(models, "all_provider_secret_values", lambda: [key])
    monkeypatch.setattr(
        models,
        "configuration",
        lambda: {"roles": {"planner": {"provider": "openai"}}, "max_context_bytes": 10000},
    )
    monkeypatch.setattr(models.tracing, "llm_span", lambda *a, **kw: pytest.fail("Unexpected trace"))
    with pytest.raises(policy.GateError, match="Possible credential") as exc:
        models.Model().complete(
            "planner",
            signature if field == "instructions" else "plan",
            {"source": {"a": {"configured": key, "source": signature, "instructions": "ok"}[field]}},
        )
    assert key not in str(exc.value) and signature not in str(exc.value)


def test_generated_sources_block_credentials_and_added_suppressions(monkeypatch):
    monkeypatch.setattr(policy, "profile", dict)
    path = "src/task_tracker/api.py"
    old = "x = 1  # noqa"

    def change(content):
        return policy.apply_changes(
            {path: old},
            policy.Changes(summary="update", files=[{"path": path, "content": content}]),
            "implementer",
        )

    assert change(old + "\ny = 2")[path].endswith("y = 2")
    with pytest.raises(policy.GateError, match="suppressions"):
        change(old + "\ny = 2  # noqa")
    with pytest.raises(policy.GateError, match="credential"):
        change("key = 'AKIA" + "A" * 16 + "'")


def test_recovered_candidates_cannot_change_or_delete_locked_dependencies():
    from sdlc_platform.live.activities import check_candidate

    base = {"uv.lock": "pinned", "main.py": "before"}
    context = {"files": base, "profile": {"manifest_hashes": {"uv.lock": "digest"}}}
    check_candidate(context, {**base, "main.py": "after"})
    for candidate in ({"main.py": "after"}, {**base, "uv.lock": "changed"}):
        with pytest.raises(policy.GateError, match="Dependency manifest"):
            check_candidate(context, candidate)


def test_benchmark_02_passes_epic_readiness_and_preserves_planned_extensions():
    import json
    from pathlib import Path

    from sdlc_platform.epics.models import Goal, Proposal
    from sdlc_platform.epics.store import ready

    path = Path(__file__).resolve().parents[1] / "docs/benchmarks/task-tracker-02.json"
    draft = json.loads(path.read_text())
    Goal.model_validate(draft["goal"])
    ready(draft)
    proposal = Proposal.model_validate(draft["proposal"])
    assert [t.key for t in proposal.tickets] == ["T1", "T2", "T3", "T4", "T5"]
    scope = {s["key"]: s for s in proposal.related_scope("T3")}
    assert scope["T4"]["depends_on"] == ["T3"]
    assert "optional priority" in scope["T4"]["requirement_excerpt"]
    assert scope["T5"]["depends_on"] == ["T4"]

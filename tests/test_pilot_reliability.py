"""Small public reproductions of the five retained-history pilot cases."""

import json

import pytest
from sdlc_platform import retrieval
from sdlc_platform.live.activities import repair_feedback
from sdlc_platform.live.models import model_payload
from sdlc_platform.live.policy import GateError, LocalModelBlock, SourceEdit, _expanded_files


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
    ctx = {
        "files": base,
        "profile": {"repository": "demo/sample"},
        "base": {"sha": "a" * 40},
        "requirement": ticket,
        "criteria": ["keep ordering"],
        "retrieval_enabled": True,
        "plan": {"steps": ["Update " + ", ".join(names)]},
    }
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
    request = {"source": source, "retrieval": meta, "verification_reports": [report], "failures": findings}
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
        {"kind": "unit_tests", "summary": "\n".join(f"FAILED tests/test_file.py::test_{i}" for i in range(n))}
        for n in (31, 9)
    ]
    result = repair_feedback(reports, {})
    assert len(result) == 40 and result[-1]["report_index"] == 1
    with pytest.raises(LocalModelBlock, match="Too many"):
        repair_feedback(reports + [reports[-1]], {})


@pytest.mark.parametrize(
    "discussion,typed,patched,attempts,release",
    [
        (False, True, True, 1, True),
        (True, True, True, 1, True),
        (False, False, True, 1, False),
        (False, True, False, 1, False),
        (False, True, True, 2, False),
    ],
)
def test_only_confirmed_local_blocks_release_own_hold(
    monkeypatch, discussion, typed, patched, attempts, release
):
    import asyncio
    from unittest.mock import AsyncMock

    from sdlc_platform.live import workflow as flow
    from temporalio.exceptions import ActivityError, ApplicationError

    wf = flow.LiveWorkflow()
    wf.s = {
        "id": "pilot",
        "spent": 1,
        "reserved": 1,
        "budget": 7,
        "operations": [],
        "discussion_spent": int(discussion),
    }
    wf.persist = AsyncMock()
    exc = ActivityError(
        "activity failed",
        scheduled_event_id=1,
        started_event_id=2,
        identity="local",
        activity_type="live_repair",
        activity_id="id",
        retry_state=None,
    )
    exc.__cause__ = ApplicationError(
        "unable to proceed", type="StudioLocalModelBlockV1" if typed else "Unknown"
    )
    monkeypatch.setattr(flow.workflow, "execute_activity", AsyncMock(side_effect=exc))
    monkeypatch.setattr(flow.workflow, "patched", lambda name: patched)
    with pytest.raises(ActivityError):
        asyncio.run(
            wf.operation(
                "live_discuss_plan" if discussion else "live_repair", {}, int(not discussion), attempts
            )
        )
    assert wf.s["spent"] == 1 and wf.s["reserved"] == 1 + int(not discussion and not release)
    assert wf.s["discussion_spent"] == int(discussion and not release)
    assert wf.s["operations"][0]["outcome"] == ("blocked_locally" if release else "unconfirmed")


def test_worker_context_block_has_distinct_type(monkeypatch):
    from types import SimpleNamespace

    from sdlc_platform.live import activities as a
    from temporalio.exceptions import ApplicationError

    monkeypatch.setattr(
        a.activity,
        "info",
        lambda: SimpleNamespace(workflow_id="id", workflow_run_id="r", activity_id="a", attempt=1),
    )
    monkeypatch.setattr(a, "validate_run_configuration", lambda cfg: None)
    monkeypatch.setattr(
        retrieval,
        "context_source",
        lambda *args: (_ for _ in ()).throw(GateError("Required context too large")),
    )

    @a.guarded
    def example(req):
        return a.model_context(req)

    with pytest.raises(ApplicationError) as error:
        example({"model_config": {}})
    assert error.value.type == "StudioLocalModelBlockV1"


def test_only_scoped_exact_targets_and_bounded_local_imports():
    files = {
        "web/src/app.ts": "import { f } from './util';",
        "web/src/util.ts": "",
        "web/src/app.test.ts": "",
        "web/src/missing.ts": "",
        "other/a.ts": "",
    }
    context = {
        "profile": {"workspace_root": "web", "stack_adapter": "node-typescript"},
        "files": files,
        "plan": {"steps": ["Edit src/app.ts. Read other/a.ts, ../src/missing.ts and web/src/app.test.ts"]},
    }
    targets = retrieval.plan_sources(context)
    assert targets == {"web/src/app.ts"}
    assert list(retrieval.preferred_dependencies(files, targets)) == ["web/src/util.ts"]


def test_manifest_measures_exact_wire_body_and_excludes_source(monkeypatch):
    from types import SimpleNamespace

    from sdlc_platform.live import models

    monkeypatch.setattr(
        models,
        "configuration",
        lambda: {
            "roles": {"planner": {"provider": "openai", "model": "example"}},
            "max_context_bytes": 180000,
            "max_output_tokens": 20,
            "prompt_version": "test",
        },
    )
    monkeypatch.setattr(models, "credential", lambda *args, **kwargs: "test")
    messages = []

    def generate(req, key):
        messages.append(req.user)
        return SimpleNamespace(model=req.model, data={}, usage={}, response_id="fake")

    monkeypatch.setitem(models.PROVIDERS, "openai", SimpleNamespace(generate=generate))
    ctx = {"source": {"app.py": "✓" * 54000}, "retrieval": {"plan_paths": ["app.py"]}}
    _, record = models.Model().complete("planner", "plan", ctx)
    manifest = record["context_manifest"]
    assert manifest["bytes"] == len(messages[0].encode()) and manifest["near_limit"] == ["app.py"]
    assert "✓" not in str(manifest)
    ctx["retrieval"]["plan_paths"] = ["lost.py"]
    with pytest.raises(LocalModelBlock):
        models.Model().complete("planner", "plan", ctx)
    assert len(messages) == 1


def test_planned_markdown_survives_when_optional_context_is_trimmed(monkeypatch):
    base = {"README.md": "original", "src/main.py": "x", "src/other.py": "x" * 5000}
    ctx = {
        "retrieval_enabled": True,
        "base": {"sha": "a" * 40},
        "requirement": "Document the new route",
        "criteria": [],
        "files": base,
        "plan": {"steps": ["Edit README.md and src/main.py."]},
    }
    monkeypatch.setattr(retrieval, "index", lambda *args: None)
    monkeypatch.setattr(retrieval, "search", lambda *args: [{"path": "src/other.py"}, {"path": "README.md"}])
    source, meta = retrieval.context_source(ctx)
    body = json.loads(model_payload({"source": source, "retrieval": meta}, 2000))
    assert body["source"] == {"README.md": "original", "src/main.py": "x"}


def test_planned_docs_respect_repository_and_workspace_boundaries():
    ctx = {
        "profile": {
            "registry_revision": 10,
            "workspace_root": "web",
            "stack_adapter": "node-typescript",
            "allowed_paths": ["web/docs/**", "README.md"],
            "protected_paths": ["web/docs/internal.md"],
        },
        "files": dict.fromkeys(["web/docs/a.md", "web/docs/internal.md", "web/other.md", "README.md"], ""),
        "plan": {"steps": ["Edit docs/a.md, docs/internal.md, other.md, README.md and docs/new.md."]},
    }
    assert retrieval.plan_sources(ctx) == {"web/docs/a.md"}

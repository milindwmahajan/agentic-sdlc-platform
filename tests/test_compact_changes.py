import copy
import json
from contextlib import nullcontext
from types import SimpleNamespace

import pytest
from sdlc_platform import operations
from sdlc_platform.live import activities, models, policy
from sdlc_platform.live.task_contracts import CREATE_TASK, GENERIC

PATH = "src/task_tracker/main.py"
TEST = {"path": "tests/test_new.py", "content": "def test_new(): assert True\n"}
BASE = "value = '📚'\r\n"
EDIT = {"path": PATH, "find": "📚", "replace": "book"}


def test_reversible_review_at_exact_limit():
    original = "".join(f"📚 {n}\r\n" for n in range(1500))
    current = "intro\n" + original.replace("📚 82\r\n", "").replace("📚 777", "seven")
    ctx = {
        "baseline_source": {PATH: original, "removed": "x" * 800, "tiny": "x", "many": "\n" * 10001},
        "source": {PATH: current, "many": "\n" * 10001},
        "contract_review_hints": ["scope"],
        "retrieval": {"_optional_paths": [PATH], "matches": []},
    }
    before = copy.deepcopy(ctx)
    payload = models.model_payload(ctx, 70000)
    data = json.loads(payload)
    assert data["source"] == ctx["source"] and data["contract_review_hints"] == ["scope"]
    assert data["baseline_source"] == {k: v for k, v in ctx["baseline_source"].items() if k != PATH}
    lines = current.splitlines(True)
    for i, j, text in reversed(data["baseline_reverse_edits"][PATH]):
        lines[i:j] = [text]
    assert "".join(lines) == original
    assert models.model_payload(ctx, len(payload.encode())) == payload
    with pytest.raises(policy.GateError, match="split the ticket"):
        models.model_payload(ctx, 50)
    assert ctx == before


def test_disjoint_baseline_keeps_original():
    ctx = {
        "baseline_source": {"a": "x" * 800},
        "source": {"a": "y" * 800},
        "contract_review_hints": ["x" * 200],
    }
    assert json.loads(models.model_payload(ctx, 1750))["baseline_source"] == ctx["baseline_source"]


def response(*edits):
    return {"summary": "change", "files": [TEST], "edits": list(edits)}


@pytest.mark.parametrize(
    ("source", "edit"),
    [
        ("aaa", {"find": "aa"}),
        (BASE, {"find": "missing"}),
        (BASE, {"find": " "}),
        (BASE, {"path": TEST["path"]}),
        (BASE, {"path": "unknown"}),
        (BASE, {"replace": "x" * 60000}),
    ],
)
def test_bad_anchor_or_size(source, edit):
    with pytest.raises(policy.GateError):
        policy.ImplementationChanges.model_validate(response({**EDIT, **edit})).expand({PATH: source})


@pytest.mark.parametrize("path", ["tests/test_locked.py", "pyproject.toml"])
def test_edit_cannot_bypass_protection(path):
    base = {path: BASE}
    changes = policy.ImplementationChanges.model_validate(response({**EDIT, "path": path})).expand(base)
    with pytest.raises(policy.GateError, match="immutable|protected"):
        policy.apply_changes(base, changes, "implementer")


def setup_activity(monkeypatch):
    monkeypatch.setattr(activities, "image_id", lambda: "image")
    monkeypatch.setattr(activities, "GitHub", lambda: nullcontext(SimpleNamespace(fresh=lambda ctx: None)))
    monkeypatch.setattr(activities, "model_context", lambda ctx: {"source": ctx["files"]})
    return {
        "profile": policy.profile(),
        "image": "image",
        "task_contract": GENERIC,
        "files": {PATH: BASE},
        "model_config": {"max_context_bytes": 10000},
    }


def test_implementation_edits(monkeypatch):
    ctx = setup_activity(monkeypatch)
    value = response(EDIT, {**EDIT, "find": "book", "replace": "new"})
    monkeypatch.setattr(models.Model, "complete", lambda *args: (value, {}))
    run = activities.live_implement.__wrapped__
    assert run(ctx)["files"] == {PATH: "value = 'new'\r\n", TEST["path"]: TEST["content"]}
    assert ctx["files"] == {PATH: BASE}
    assert run({**ctx, "task_contract": CREATE_TASK})["stop_code"] == "implementation_policy"


def test_incomplete_call_keeps_usage_and_discards_content(monkeypatch):
    ctx = setup_activity(monkeypatch)
    monkeypatch.setattr(operations, "require_disk", lambda: None)
    monkeypatch.setattr(models, "credential", lambda *a, **k: "dummy")
    monkeypatch.setattr(
        models,
        "configuration",
        lambda: {
            "roles": {"implementer": {"provider": "openai", "model": "test"}},
            "prompt_version": "test",
            "max_context_bytes": 10000,
            "max_output_tokens": 24000,
        },
    )
    calls = []

    def post(*args, **kwargs):
        calls.append(1)
        return {
            "id": "response-1",
            "choices": [{"finish_reason": "length", "message": {"content": "partial data"}}],
            "usage": {"prompt_tokens": 57, "completion_tokens": 24000, "total_tokens": 24057},
        }

    monkeypatch.setattr(models, "post", post)
    result = activities.live_implement.__wrapped__(ctx)
    assert result["stop_code"] == "incomplete_output" and calls == [1]
    assert result["usage"]["usage"]["total_tokens"] == 24057
    assert result["usage"]["response_id"] == "response-1"
    assert "partial data" not in str(result) and "schema_feedback" not in result and "files" not in result


@pytest.mark.parametrize("content", [None, "invalid"])
def test_invalid_json_keeps_usage(content):
    with pytest.raises(models.InvalidProviderOutput) as exc:
        models._chat_response(
            {
                "choices": [{"finish_reason": "stop", "message": {"content": content}}],
                "usage": {"total_tokens": 42},
            },
            "test",
            compatible=False,
        )
    assert exc.value.result.data == {} and exc.value.result.usage["total_tokens"] == 42


def test_documentation_selector_hints():
    code = """section = next(t for t in re.split(pattern, readme) if route in t)
section = readme.split("/tasks",1)[1]
section = readme.split("### Listing overdue tasks",1)[1]"""
    hints = activities.contract_review_hints({"files": {}}, {"tests/test_readme.py": code})
    assert [h["line"] for h in hints] == [1, 2]


def test_evaluation_uses_expanded_candidate_and_counts_rejected_calls():
    from sdlc_platform.evals import runner, sandbox_runner

    case = {"inputs": {"files": {PATH: BASE}}, "reference_outputs": {}}
    result = sandbox_runner.evaluate_implementer_candidate(response(EDIT), case)
    assert result["_execution"]["policy_ok"]
    assert result["files"][-1]["content"] == BASE.replace("📚", "book")
    assert not sandbox_runner.evaluate_implementer_candidate(response({**EDIT, "find": "missing"}), case)[
        "_execution"
    ]["policy_ok"]

    def rejected(*args):
        exc = models.InvalidProviderOutput("incomplete", None)
        exc.record = {"usage": {"total_tokens": 99}}
        raise exc

    output, usage = runner._trial_completion(SimpleNamespace(complete=rejected), "implementer", "", {})
    assert output.get("_error") and usage["usage"]["total_tokens"] == 99


@pytest.mark.parametrize(
    ("title", "stem"),
    [
        ("PUT /tasks/{task_id}/priority with a strict JSON priority", "put_tasks_priority"),
        ("GET /productivity/overdue?as_of=2026-12-13", "get_productivity_overdue"),
        ("Extend /productivity/overdue with optional priority", "extend_productivity_overdue_with"),
        ("x" * 50, "x" * 32),
    ],
)
def test_suggested_acceptance_paths_use_complete_words(title, stem):
    assert activities._unused_acceptance_test_path({}, {}, title) == f"tests/test_acceptance_{stem}.py"


@pytest.mark.parametrize(
    ("text", "anchor", "reason"),
    [
        ("hello", "private fragment", "no match"),
        ("aaaa", "aa", "multiple locations"),
        ("hello", " ", "nonblank anchor"),
    ],
)
def test_safe_correction_for_malformed_edits(monkeypatch, text, anchor, reason):
    ctx = setup_activity(monkeypatch)
    ctx["files"][PATH] = text
    value = response({**EDIT, "find": anchor})
    monkeypatch.setattr(models.Model, "complete", lambda *args: (value, {"role": "implementer"}))
    run = activities.live_implement.__wrapped__
    result = run(ctx)
    assert reason in result["schema_feedback"] and "edits.0.find" in result["schema_feedback"]
    assert "private fragment" not in str(result) and "files" not in result
    assert result["usage"]["role"] == "implementer"
    value["edits"][0]["path"] = "private fragment"
    assert "schema_feedback" not in run(ctx)
    value["edits"][0]["private fragment"] = True
    assert run(ctx)["schema_feedback"] == "edits.0 (extra_forbidden)"


def test_duplicate_edit_mode_is_distinct_from_unknown_source():
    with pytest.raises(policy.EditFormatError, match="also appears in files"):
        policy.ImplementationChanges.model_validate(response({**EDIT, "path": TEST["path"]})).expand(
            {TEST["path"]: BASE}
        )


def test_error_schema_review_hint_covers_referenced_or_inline_errors():
    code = """error = responses["422"]["content"]["application/json"]["schema"]
detail = error["properties"]["detail"]
assert detail["type"] == "array" """
    hints = activities.contract_review_hints({"files": {}}, {"tests/test_errors.py": code})
    assert len(hints) == 1 and hints[0]["line"] == 1 and "anyOf" in hints[0]["reason"]

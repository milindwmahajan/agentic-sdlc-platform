import json
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from typing import ClassVar
from unittest.mock import MagicMock
from uuid import UUID

import pytest
from sdlc_platform import storage
from sdlc_platform.live import diagnostics, models, sandbox, tracing
from sdlc_platform.live.activities import guarded
from sdlc_platform.live.models import ModelResponse
from sdlc_platform.prs import service as pr_service
from temporalio.testing import ActivityEnvironment


class FakeRunTree:
    instances: ClassVar[list["FakeRunTree"]] = []
    fail_post: bool = False
    fail_patch: bool = False
    fail_get_url: bool = False
    url_to_return: str = "https://smith.langchain.com/o/org/projects/p/proj/r/run-1"

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.id = kwargs.get("id") or UUID("11111111-1111-5111-8111-111111111111")
        self.name = kwargs.get("name")
        self.run_type = kwargs.get("run_type")
        self.trace_id = kwargs.get("trace_id") or self.id
        self.parent_run_id = kwargs.get("parent_run_id")
        self.parent_dotted_order = kwargs.get("parent_dotted_order")
        self.dotted_order = f"20261208T000000Z{self.id}"
        self.extra = dict(kwargs.get("extra") or {})
        self.posted = False
        self.patched = False
        self.ended_outputs = None
        self.ended_error = None
        self.children: list[FakeRunTree] = []
        FakeRunTree.instances.append(self)

    def post(self):
        if FakeRunTree.fail_post:
            raise RuntimeError("langsmith post outage")
        self.posted = True

    def get_url(self):
        if FakeRunTree.fail_get_url:
            raise RuntimeError("url unavailable")
        return FakeRunTree.url_to_return

    def create_child(self, **kwargs):
        child = FakeRunTree(
            **kwargs,
            trace_id=self.trace_id,
            parent_run_id=self.id,
            parent_dotted_order=self.dotted_order,
        )
        self.children.append(child)
        return child

    def end(self, *, outputs=None, error=None):
        self.ended_outputs = outputs
        self.ended_error = error

    def patch(self):
        if FakeRunTree.fail_patch:
            raise RuntimeError("langsmith patch outage")
        self.patched = True


@pytest.fixture(autouse=True)
def clean_tracing_state(monkeypatch):
    FakeRunTree.instances.clear()
    FakeRunTree.fail_post = False
    FakeRunTree.fail_patch = False
    FakeRunTree.fail_get_url = False
    FakeRunTree.url_to_return = "https://smith.langchain.com/o/org/projects/p/proj/r/run-1"
    tracing.reset_client()
    for key in (
        "LANGSMITH_TRACING",
        "LANGSMITH_API_KEY",
        "LANGSMITH_PROJECT",
        "LANGSMITH_ENDPOINT",
        "SDLC_TRACE_MODE",
        "DATABASE_URL",
    ):
        monkeypatch.delenv(key, raising=False)
    yield
    tracing.reset_client()


@pytest.fixture
def diag_records(monkeypatch):
    captured = []
    monkeypatch.setattr(diagnostics, "_sink", captured.append)
    return captured


def _enable_tracing(monkeypatch, mode="scrubbed"):
    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    monkeypatch.setenv("LANGSMITH_API_KEY", "lsv2_pt_" + "a" * 24)
    monkeypatch.setenv("LANGSMITH_PROJECT", "sdlc-test-proj")
    monkeypatch.setenv("SDLC_TRACE_MODE", mode)
    fake_client = MagicMock()
    monkeypatch.setattr(tracing, "Client", lambda **kwargs: fake_client)
    monkeypatch.setattr(tracing, "RunTree", FakeRunTree)
    return fake_client


def test_config_activation_and_status_summary(monkeypatch):
    assert tracing.enabled() is False
    assert tracing.status_summary() == {"enabled": False, "mode": "off", "project": None}

    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    assert tracing.enabled() is False  # Missing API key

    monkeypatch.setenv("LANGSMITH_API_KEY", "lsv2_pt_" + "x" * 20)
    monkeypatch.setenv("SDLC_TRACE_MODE", "invalid_mode")
    assert tracing.trace_mode() == "off"
    assert tracing.enabled() is False

    monkeypatch.setenv("SDLC_TRACE_MODE", "metadata_only")
    monkeypatch.setenv("LANGSMITH_PROJECT", "  ")
    assert tracing.enabled() is True
    assert tracing.project_name() == "agentic-sdlc-platform"
    summary = tracing.status_summary()
    assert summary == {"enabled": True, "mode": "metadata_only", "project": "agentic-sdlc-platform"}
    assert "lsv2_pt_" not in json.dumps(summary)


def test_deterministic_ids_and_safe_trace_url():
    id1 = tracing.root_run_id("live-123")
    id2 = tracing.root_run_id("live-123")
    id3 = tracing.root_run_id("live-456")
    assert id1 == id2 != id3
    assert id1.version == 7
    assert tracing.feedback_id("live-123", "pr_merged") == tracing.feedback_id("live-123", "pr_merged")
    assert tracing.feedback_id("live-123", "pr_merged") != tracing.feedback_id("live-123", "pr_published")

    assert tracing.safe_trace_url("https://smith.langchain.com/o/org/r/1") == (
        "https://smith.langchain.com/o/org/r/1"
    )
    assert tracing.safe_trace_url(None) is None
    assert tracing.safe_trace_url("http://smith.langchain.com/r/1") is None
    assert tracing.safe_trace_url("javascript:alert(1)") is None
    assert tracing.safe_trace_url("https://user:pass@smith.langchain.com/r/1") is None
    assert tracing.safe_trace_url("https://smith.langchain.com/bad space") is None
    monkeypatch_parsed_url = "https://smith.langchain.com/r/1"
    assert tracing.safe_trace_url(f"  {monkeypatch_parsed_url}  ") == monkeypatch_parsed_url


def test_safe_trace_url_handles_urlparse_edge(monkeypatch):
    monkeypatch.setattr(
        tracing, "urlparse", lambda _: SimpleNamespace(scheme="http", netloc="x", username=None)
    )
    assert tracing.safe_trace_url("https://smith.langchain.com/r/1") is None


def test_scrub_and_metadata_only_redaction(monkeypatch):
    runtime_github = "ghp_" + "9" * 20
    monkeypatch.setenv("LIVE_GITHUB_TOKEN", runtime_github)
    monkeypatch.setenv("LIVE_OPENAI_API_KEY", "sk-" + "z" * 20)

    pem_key = "-----BEGIN " + "RSA PRIVATE KEY-----\nabc123\n-----END " + "RSA PRIVATE KEY-----"
    payload = {
        "api_key": "secret-val",
        "Authorization": "Bearer " + "tok_" + "b" * 16,
        "cookie_header": "session=xyz",
        "nested": [
            (
                "openai=" + "sk-proj-" + "c" * 20,
                "anthropic=" + "sk-ant-" + "d" * 20,
                "gh_pat=" + "github_pat_" + "e" * 24,
                "ls=" + "lsv2_sk_" + "f" * 20,
                "db=" + "postgresql://user:" + "superpass@db:5432/app",
                "gh=" + runtime_github,
                pem_key,
            )
        ],
        "count": 42,
        "flag": True,
        "empty": None,
        "custom": object(),
        "long": "A" * 100,
    }
    cleaned = tracing.scrub(payload, mode="scrubbed", max_str=20)
    dumped = json.dumps(cleaned)
    assert cleaned["api_key"] == "[REDACTED]"
    assert cleaned["Authorization"] == "[REDACTED]"
    assert cleaned["cookie_header"] == "[REDACTED]"
    for leaked in (
        "secret-val",
        "sk-proj-",
        "sk-ant-",
        "github_pat_",
        "lsv2_sk_",
        "superpass",
        runtime_github,
        "PRIVATE KEY",
    ):
        assert leaked not in dumped
    assert cleaned["count"] == 42
    assert cleaned["flag"] is True
    assert cleaned["empty"] is None
    assert cleaned["long"].endswith("... [truncated]")

    meta_only = tracing.scrub(
        {
            "role": "planner",
            "system": "secret source code",
            "files": {"a.py": "print(1)"},
            "output": ["item1", "item2"],
            "raw_other": 123,
        },
        mode="metadata_only",
    )
    assert meta_only["role"] == "planner"
    assert meta_only["system"]["redacted"] is True
    assert meta_only["files"] == {
        "redacted": True,
        "mode": "metadata_only",
        "bytes": len("{'a.py': 'print(1)'}"),
        "keys": 1,
    }
    assert meta_only["output"]["keys"] == 2
    assert tracing.redact_payload(123) == {"redacted": True, "mode": "metadata_only", "bytes": 0}


def test_client_caching_with_custom_endpoint(monkeypatch):
    created = []

    def fake_client(**kwargs):
        created.append(kwargs)
        return SimpleNamespace(kwargs=kwargs)

    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    monkeypatch.setenv("LANGSMITH_API_KEY", "lsv2_pt_" + "k" * 20)
    monkeypatch.setenv("LANGSMITH_ENDPOINT", "https://eu.api.smith.langchain.com")
    monkeypatch.setattr(tracing, "Client", fake_client)

    c1 = tracing._get_client()
    c2 = tracing._get_client()
    assert c1 is c2
    assert created == [{"api_key": "lsv2_pt_" + "k" * 20, "api_url": "https://eu.api.smith.langchain.com"}]


def test_disabled_tracing_is_strict_noop(monkeypatch):
    monkeypatch.setattr(
        tracing, "Client", lambda **_: pytest.fail("Client must not be constructed when disabled")
    )
    assert tracing.ensure_root_run("run-off") is None
    with tracing.activity_span("run-off", "live_prepare") as act:
        act.set_outputs({"x": 1})
    with tracing.llm_span("planner", "openai", "gpt-4.1", "sys", "usr") as llm:
        llm.record_response({"ok": True}, {"total_tokens": 5})
    with tracing.sandbox_span("verify", 2) as sb:
        sb.set_outputs({"exit_code": 0})
    assert tracing.sync_snapshot_feedback({"id": "run-off", "mode": "live", "state": "pr_opened"}) == []
    assert tracing.record_pr_feedback("run-off", {"state": "pr_merged"}) is None


def test_hierarchical_spans_and_persistence(monkeypatch, diag_records):
    _enable_tracing(monkeypatch)
    saved = []
    meta = tracing.ensure_root_run("live-no-db", mode="epic")
    assert meta is not None and meta["trace_url"] == FakeRunTree.url_to_return
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@localhost/db")
    monkeypatch.setattr(storage, "save_run_trace", lambda *args: saved.append(args))

    meta = tracing.ensure_root_run(
        "live-1",
        repository="o/r",
        title="Add health",
        mode="live",
        metadata={"base_sha": "abc"},
    )
    assert meta["trace_url"] == FakeRunTree.url_to_return
    assert len(saved) == 1 and saved[0][0] == "live-1"

    with tracing.activity_span(
        "live-1", "live_implement", attempt=1, repository="o/r", inputs={"k": "v"}
    ) as act:
        with tracing.llm_span(
            "implementer",
            "openai",
            "gpt-4.1",
            "sys",
            "usr",
            prompt_version="v24",
            reasoning_effort="low",
        ) as llm:
            llm.record_response(
                {"summary": "done"},
                {"input_tokens": 10, "output_tokens": 20, "total_tokens": 30},
                "resp-1",
                "gpt-4.1",
            )
        with tracing.sandbox_span("verify", 3, stack_adapter="python-pytest-ruff") as sb:
            sb.set_outputs({"exit_code": 0})
        act.set_outputs({"status": "ok"})

    # Standalone spans without active parent activity span
    with tracing.llm_span("planner", "anthropic", "claude", "sys", "usr") as solo_llm:
        solo_llm.record_response({"ok": True}, None)
    with tracing.sandbox_span("format", 1) as solo_sb:
        solo_sb.set_outputs({"exit_code": 0})

    _, root, act_tree, llm_tree, sb_tree, solo_llm_tree, solo_sb_tree = FakeRunTree.instances
    assert root.posted is True
    assert act_tree.parent_run_id == root.id
    assert act_tree.parent_dotted_order == root.dotted_order
    assert llm_tree.parent_run_id == act_tree.id
    assert llm_tree.extra["metadata"]["usage_metadata"]["total_tokens"] == 30
    assert llm_tree.extra["metadata"]["reasoning_effort"] == "low"
    assert sb_tree.parent_run_id == act_tree.id
    assert solo_llm_tree.parent_run_id is None
    assert solo_sb_tree.parent_run_id is None
    assert not diag_records


def test_span_context_isolated_across_threads(monkeypatch):
    _enable_tracing(monkeypatch)

    def work(run_id: str):
        with (
            tracing.activity_span(run_id, "live_review"),
            tracing.llm_span("code_review", "openai", "gpt-4.1", "s", "u"),
        ):
            assert tracing._active_span.get() is not None
        assert tracing._active_span.get() is None

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(work, ["r-1", "r-2"]))
    assert tracing._active_span.get() is None


def test_fail_safe_on_langsmith_and_storage_outages(monkeypatch, diag_records, caplog):
    _enable_tracing(monkeypatch)
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@localhost/db")
    monkeypatch.setattr(storage, "save_run_trace", lambda *_: (_ for _ in ()).throw(RuntimeError("db down")))
    FakeRunTree.fail_get_url = True
    token = diagnostics.begin(run_id="live-err")
    try:
        meta = tracing.ensure_root_run("live-err")
        assert meta["trace_url"] is None
        assert any(r["event"] == "langsmith_trace_failed" for r in diag_records)

        diag_records.clear()
        FakeRunTree.fail_post = True
        assert tracing.ensure_root_run("live-post-fail") is None
        with tracing.activity_span("live-err", "live_prepare") as act:
            act.set_outputs({"ok": True})
        with tracing.llm_span("planner", "openai", "gpt-4.1", "s", "u") as llm:
            llm.record_response({}, {})
        with tracing.sandbox_span("verify", 1) as sb:
            sb.set_outputs({})
        assert len([r for r in diag_records if r["event"] == "langsmith_trace_failed"]) >= 4

        diag_records.clear()
        FakeRunTree.fail_post = False
        FakeRunTree.fail_patch = True
        with pytest.raises(ValueError, match="boom"), tracing.activity_span("live-err", "live_prepare"):
            with (
                pytest.raises(ValueError, match="inner-llm"),
                tracing.llm_span("planner", "openai", "gpt-4.1", "s", "u"),
            ):
                raise ValueError("inner-llm")
            with pytest.raises(ValueError, match="inner-sb"), tracing.sandbox_span("verify", 1):
                raise ValueError("inner-sb")
            raise ValueError("boom")
        assert len([r for r in diag_records if r["event"] == "langsmith_trace_failed"]) == 3
    finally:
        diagnostics.end(token)
    assert "langsmith_trace_failed" in caplog.text


def test_sync_snapshot_feedback_and_pr_feedback(monkeypatch, diag_records):
    client = _enable_tracing(monkeypatch)

    # Non-live ignored
    assert tracing.sync_snapshot_feedback({"id": "sim-1", "mode": "simulation", "state": "reviewed"}) == []

    # Non-terminal approved run emits only human_plan_approved
    emitted = tracing.sync_snapshot_feedback(
        {
            "id": "live-1",
            "mode": "live",
            "state": "implementing",
            "plan_approval": {"actor": {"label": "owner"}},
        }
    )
    assert emitted == ["human_plan_approved"]
    assert client.create_feedback.call_count == 1
    assert client.create_feedback.call_args.kwargs["trace_id"] == tracing.root_run_id("live-1")

    # Terminal pr_opened with passing evidence and 0 repair cycles
    client.reset_mock()
    emitted = tracing.sync_snapshot_feedback(
        {
            "id": "live-1",
            "mode": "live",
            "state": "pr_opened",
            "cycle": 0,
            "candidate": "sha1",
            "pr": {"number": 5, "url": "https://github.com/o/r/pull/5"},
            "plan_approval": {"actor": {"label": "owner"}},
            "evidence": [
                {"kind": "lint", "status": "passed"},
                {"kind": "unit_tests", "status": "passed"},
                {"kind": "regression_tests", "status": "passed"},
                {"kind": "code_review", "status": "passed", "findings": []},
                {"kind": "security_review", "status": "passed", "findings": []},
            ],
        }
    )
    assert set(emitted) == {
        "human_plan_approved",
        "sandbox_tests_passed",
        "first_pass_verified",
        "code_review_passed",
        "security_review_passed",
        "repair_cycles_used",
        "pr_published",
    }
    client.update_run.assert_called_once()

    # Terminal cancelled without approval
    client.reset_mock()
    emitted = tracing.sync_snapshot_feedback(
        {
            "id": "live-2",
            "mode": "live",
            "state": "cancelled",
            "cycle": 2,
            "events": [{"message": "Cancelled by operator"}],
            "evidence": [
                {"kind": "lint", "status": "passed"},
                {"kind": "unit_tests", "status": "failed"},
                {"kind": "regression_tests", "status": "passed"},
                {"kind": "security_review", "status": "failed", "findings": ["SQLi"]},
            ],
        }
    )
    assert "human_plan_approved" in emitted
    scores = {c.kwargs["key"]: c.kwargs["score"] for c in client.create_feedback.call_args_list}
    assert scores["human_plan_approved"] == 0.0
    assert scores["sandbox_tests_passed"] == 0.0
    assert scores["first_pass_verified"] == 0.0
    assert scores["security_review_passed"] == 0.0
    assert scores["repair_cycles_used"] == 2.0
    assert scores["pr_published"] == 0.0

    # Feedback failure is fail-safe
    client.create_feedback.side_effect = RuntimeError("feedback failed")
    token = diagnostics.begin(run_id="live-1")
    try:
        assert tracing.sync_snapshot_feedback({"id": "live-1", "mode": "live", "state": "expired"}) == []
        assert tracing.record_pr_feedback("live-1", {"state": "pr_merged", "merge_commit_sha": "abc"}) is None
    finally:
        diagnostics.end(token)
    assert any(r["event"] == "langsmith_trace_failed" for r in diag_records)

    # PR feedback happy paths + non-terminal no-op
    client.create_feedback.side_effect = None
    client.reset_mock()
    assert tracing.record_pr_feedback("live-1", {"state": "pr_open_clean"}) is None
    assert (
        tracing.record_pr_feedback("live-1", {"state": "pr_merged", "merge_commit_sha": "m1"}) == "pr_merged"
    )
    assert tracing.record_pr_feedback("live-1", {"state": "pr_closed_unmerged"}) == "pr_merged"
    assert [c.kwargs["score"] for c in client.create_feedback.call_args_list] == [1.0, 0.0]


def test_integrations_with_model_activity_sandbox_persist_and_pr(monkeypatch, diag_records):
    client = _enable_tracing(monkeypatch)
    monkeypatch.setenv("LIVE_MODEL", "gpt-4.1")
    monkeypatch.setenv("LIVE_OPENAI_API_KEY", "sk-" + "m" * 20)
    monkeypatch.setattr(
        models.PROVIDERS["openai"],
        "generate",
        lambda req, key: ModelResponse(
            {"ok": True}, req.model, "resp-9", {"input_tokens": 5, "output_tokens": 6, "total_tokens": 11}
        ),
    )

    @guarded
    def sample_activity(req):
        out, usage = models.Model().complete(
            "planner",
            "Return JSON",
            {"_model_config": models.configuration()},
        )
        return {"out": out, "usage": usage}

    res = ActivityEnvironment().run(sample_activity, {})
    assert res["out"] == {"ok": True}
    assert any(t.name == "sample_activity" and t.patched for t in FakeRunTree.instances)
    assert any(t.name == "llm:planner" and t.patched for t in FakeRunTree.instances)

    # live_persist wires save_snapshot + sync_snapshot_feedback
    saved_snaps = []
    import sdlc_platform.live.worker as live_worker

    monkeypatch.setattr(live_worker, "save_snapshot", saved_snaps.append)
    import asyncio

    asyncio.run(
        live_worker.live_persist(
            {"id": "live-p1", "mode": "live", "state": "pr_opened", "plan_approval": {"actor": "a"}}
        )
    )
    assert len(saved_snaps) == 1
    assert client.create_feedback.call_count >= 1

    # sandbox span integration
    monkeypatch.setattr(sandbox, "image_id", lambda: "sha256:" + "a" * 64)
    monkeypatch.setattr("sdlc_platform.operations.require_disk", lambda: None)
    monkeypatch.setattr(sandbox, "docker", lambda *a, **kw: SimpleNamespace(stdout="img-1\n", returncode=0))
    monkeypatch.setattr(
        sandbox,
        "execute",
        lambda name: (
            0,
            json.dumps(
                [
                    {"kind": "lint", "status": "passed"},
                    {
                        "kind": "unit_tests",
                        "status": "passed",
                        "tests": 4,
                        "failures": 0,
                        "errors": 0,
                        "skipped": 0,
                    },
                    {
                        "kind": "regression_tests",
                        "status": "passed",
                        "tests": 4,
                        "failures": 0,
                        "errors": 0,
                        "skipped": 0,
                    },
                ]
            ).encode(),
        ),
    )
    ev = sandbox.verify({"README.md": "hi"}, {"README.md": "hi"}, "cand-1")
    assert len(ev) == 3
    assert any(t.name == "sandbox:verify" and t.patched for t in FakeRunTree.instances)

    # pr_service.refresh invokes record_pr_feedback
    client.reset_mock()
    from contextlib import nullcontext

    monkeypatch.setattr("sdlc_platform.repositories.context.for_slug", lambda *a, **kw: nullcontext())
    monkeypatch.setattr(
        pr_service, "get_snapshot", lambda rid: {"id": rid, "repository": "o/r", "pr": {"number": 1}}
    )
    monkeypatch.setattr(
        pr_service, "GitHub", lambda: MagicMock(__enter__=lambda s: s, __exit__=lambda *a: None)
    )
    monkeypatch.setattr(
        pr_service, "inspect", lambda gh, run: ({}, {"state": "pr_merged", "merge_commit_sha": "sha99"})
    )
    monkeypatch.setattr(pr_service.store, "observe", lambda rid, obs: obs)
    pr_service.refresh("live-p1")
    assert client.create_feedback.call_args.kwargs["key"] == "pr_merged"


def test_resolve_root_dotted_order_db_fallback_and_fail_safe(monkeypatch, diag_records):
    tracing._root_dotted_orders.clear()
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert tracing._resolve_root_dotted_order("live-db-1") is None

    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@localhost/db")
    calls = []
    monkeypatch.setattr(
        storage,
        "get_run_trace_dotted_order",
        lambda rid: calls.append(rid) or "20261209T000000Zabc",
    )
    assert tracing._resolve_root_dotted_order("live-db-1") == "20261209T000000Zabc"
    assert tracing._resolve_root_dotted_order("live-db-1") == "20261209T000000Zabc"
    assert calls == ["live-db-1"]

    tracing._root_dotted_orders.clear()
    monkeypatch.setattr(
        storage,
        "get_run_trace_dotted_order",
        lambda _: (_ for _ in ()).throw(RuntimeError("db down")),
    )
    token = diagnostics.begin(run_id="live-db-err")
    try:
        assert tracing._resolve_root_dotted_order("live-db-err") is None
        assert any(r["event"] == "langsmith_trace_failed" for r in diag_records)
    finally:
        diagnostics.end(token)


def test_guarded_live_prepare_creates_root_before_activity_span(monkeypatch):
    _enable_tracing(monkeypatch)
    monkeypatch.delenv("SDLC_REPOSITORY_REGISTRY", raising=False)
    tracing._root_dotted_orders.clear()

    @guarded
    def live_prepare(req):
        return {"ok": True}

    env = ActivityEnvironment()
    res = env.run(live_prepare, {"title": "Test live prepare"})
    assert res == {"ok": True}
    root_tree, act_tree = FakeRunTree.instances[:2]
    assert root_tree.name == "sdlc_live_run"
    assert root_tree.posted is True
    assert act_tree.name == "live_prepare"
    assert act_tree.parent_run_id == root_tree.id
    assert act_tree.parent_dotted_order == root_tree.dotted_order

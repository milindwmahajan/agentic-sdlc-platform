from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import json
import tarfile
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest
from sdlc_platform.live import (
    acceptance_contract,
    activities,
    catalog,
    diagnostics,
    merge,
    merge_workflow,
    models,
    policy,
    providers,
    repair_context,
    sandbox,
    task_contracts,
    worker,
)
from sdlc_platform.live import (
    workflow as live_workflow,
)
from sdlc_platform.live.policy import Changes, FileChange, GateError, RepairChanges
from sdlc_platform.repositories.context import scope
from sdlc_platform.storage import migrate
from temporalio.exceptions import ActivityError


def _reset_env_and_db(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LIVE_MODEL", "gpt-4.1")
    monkeypatch.setenv("LIVE_MODEL_PROVIDER", "openai")
    monkeypatch.setenv("LIVE_OPENAI_API_KEY", "sk-" + "a" * 20)
    monkeypatch.setenv("LIVE_GITHUB_TOKEN", "ghp-test-token")
    monkeypatch.setenv("LIVE_SANDBOX_IMAGE", "sha256:" + "a" * 64)
    monkeypatch.setenv("LIVE_REPOSITORY", "example/task-tracker-pilot")
    monkeypatch.setenv("LIVE_BASE_BRANCH", "main")
    monkeypatch.setenv("LIVE_APPROVED_TREE", "t" * 40)
    monkeypatch.setenv("LIVE_POLICY_TREE", "t" * 40)
    monkeypatch.setenv("LIVE_BASELINE_TESTS", "1")
    monkeypatch.setenv("LIVE_MAX_COMPLETION_TOKENS", "1200")
    monkeypatch.setenv("LIVE_MAX_CALLS", "7")
    monkeypatch.setenv("LIVE_MAX_REPAIRS", "2")
    monkeypatch.setenv("LIVE_MAX_CONTEXT_BYTES", "180000")
    monkeypatch.setenv("SDLC_REPOSITORY_REGISTRY", "0")
    db_url = pytest.importorskip("os").environ.get("TICKET_TEST_DATABASE_URL")
    if db_url:
        monkeypatch.setenv("DATABASE_URL", db_url)
        migrate()


def test_live_acceptance_contract_task_contracts_diagnostics_repair_context_and_merge_workflow(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # acceptance_contract.py lines 25-26, 35, 67, 70, 86
    criteria = ["Trim outer whitespace on titles and preserve internal whitespace."]
    changes = Changes(
        summary="Test syntax and edge ast forms cleanly",
        files=[
            FileChange(path="tests/test_bad.py", content="def broken(\n"),
            FileChange(
                path="tests/test_forms.py",
                content=(
                    "def test_break_subscript(client):\n"
                    "    resp = client.post('/tasks', json={'title': '  hello  '})\n"
                    "    resp[0] = client.post('/tasks', json={'title': 'x'})\n"
                    "def test_non_eq(client):\n"
                    "    assert x != 'other'\n"
                    "def test_const_left(client):\n"
                    "    assert 'hello' == resp.json()['title']\n"
                    "def test_call_json(client):\n"
                    "    assert helper().json()['title'] == 'hello'\n"
                    "def test_ok(client):\n"
                    "    r = client.post('/tasks', json={'title': '  hi   there  '})\n"
                    "    assert r.json()['title'] == 'hi   there'\n"
                ),
            ),
        ],
    )
    acceptance_contract.validate_title_examples(changes, criteria)

    # diagnostics.configure (lines 41-46)
    saved_handlers = list(diagnostics.logger.handlers)
    try:
        diagnostics.logger.handlers.clear()
        emitted: list[dict] = []
        diagnostics.configure(lambda ev: emitted.append(ev))
        assert len(diagnostics.logger.handlers) == 1
        assert diagnostics.logger.propagate is False
        tok = diagnostics.begin(run_id="diag-run-1")
        try:
            diagnostics.emit("test_ev")
        finally:
            diagnostics.end(tok)
        assert emitted
    finally:
        diagnostics.logger.handlers[:] = saved_handlers
        diagnostics.configure(None)

    # repair_context.py lines 12-13 (SyntaxError ignored)
    assert repair_context.candidate_hazards({"broken.py": "def x("}) == []

    # task_contracts.py lines 44, 48
    payload = task_contracts.approval_payload(
        {
            "requirement": "R",
            "criteria": ["C1"],
            "base": {"sha": "a" * 40},
            "plan": [],
            "profile": {},
            "image": "sha256:" + "a" * 64,
            "model_config": {},
            "retrieval_enabled": True,
            "external_ticket": {"provider": "github"},
            "task_contract": "create_task",
            "merge_policy": {"mode": "manual"},
        }
    )
    assert payload["retrieval_enabled"] is True and payload["external_ticket"]["provider"] == "github"

    # merge_workflow.py line 13
    monkeypatch.setattr(
        merge_workflow.workflow,
        "execute_activity",
        lambda name, req, **kw: asyncio.sleep(0, result={"ready": True, "name": name}),
    )
    res = asyncio.run(merge_workflow.MergeCapabilityWorkflow().run({"r": 1}))
    assert res["ready"] is True


def test_live_catalog_and_models_all_branches(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    _reset_env_and_db(monkeypatch)
    # Remove any file secrets override
    missing_env_file = tmp_path / "no-providers.env"
    monkeypatch.setenv("SDLC_PROVIDERS_ENV_FILE", str(missing_env_file))

    # catalog.py: bad JSON / >40 entries
    bad_cat = tmp_path / "bad.json"
    bad_cat.write_text("{bad")
    monkeypatch.setenv("LIVE_MODEL_CATALOG", str(bad_cat))
    with pytest.raises(GateError, match="Model catalog could not be read"):
        catalog.raw_catalog_entries()

    big_cat = tmp_path / "big.json"
    big_cat.write_text(json.dumps([{"provider": "openai", "model": f"m-{i}"} for i in range(41)]))
    monkeypatch.setenv("LIVE_MODEL_CATALOG", str(big_cat))
    with pytest.raises(GateError, match="at most 40"):
        catalog.raw_catalog_entries()

    # Empty valid catalog + custom endpoints/models (with missing endpoint_id skipped, valid endpoint included)
    empty_cat = tmp_path / "empty.json"
    empty_cat.write_text("[]")
    monkeypatch.setenv("LIVE_MODEL_CATALOG", str(empty_cat))
    monkeypatch.setenv("LIVE_COMPAT_LOCAL_VLLM_API_KEY", "sk-compat-key")
    ep = {
        "id": "local-vllm",
        "display_name": "Local vLLM",
        "base_url": "https://vllm.example.com/v1",
        "auth_required": True,
    }
    monkeypatch.setattr(catalog, "list_model_endpoints", lambda: [ep])
    monkeypatch.setattr(
        catalog,
        "list_custom_models",
        lambda enabled_only=True: [
            {"id": "c-skip", "provider": "openai_compatible", "model": "m1", "endpoint_id": "missing-ep"},
            {
                "id": "c-ok",
                "provider": "openai_compatible",
                "model": "qwen2.5-coder",
                "endpoint_id": "local-vllm",
                "display_label": "Qwen Coder",
            },
            {
                "id": "c-openai",
                "provider": "openai",
                "model": "gpt-4.1-mini",
                "reasoning_effort": "low",
                "display_label": "GPT Mini",
            },
        ],
    )
    entries = catalog.raw_catalog_entries()
    assert any(e.get("custom_id") == "c-ok" for e in entries)
    cat_data = catalog.model_catalog()
    assert any(o.get("custom") and o.get("endpoint_name") == "Local vLLM" for o in cat_data["options"])
    assert any(p.get("endpoint_id") == "local-vllm" for p in cat_data["providers"])

    # endpoint availability failure -> False in provider_availability_map
    monkeypatch.delenv("LIVE_COMPAT_LOCAL_VLLM_API_KEY", raising=False)
    monkeypatch.delenv("LIVE_OPENAI_COMPATIBLE_API_KEY", raising=False)
    avail = catalog.provider_availability_map()
    assert avail["openai_compatible:local-vllm"] is False

    # catalog validation errors (extra key, bad model, invalid reasoning_effort, compat missing base_url)
    bad_entry_cat = tmp_path / "extra.json"
    monkeypatch.setenv("LIVE_MODEL_CATALOG", str(bad_entry_cat))
    for payload, msg in [
        ([{"provider": "openai", "model": "gpt-4.1", "extra": 1}], "Invalid model catalog entry"),
        ([{"provider": "openai", "model": " "}], "Invalid provider or model"),
        (
            [{"provider": "anthropic", "model": "claude-3-7", "reasoning_effort": "low"}],
            "Unsupported reasoning",
        ),
        ([{"provider": "openai_compatible", "model": "m"}], "require a registered endpoint"),
    ]:
        bad_entry_cat.write_text(json.dumps(payload))
        with pytest.raises(GateError, match=msg):
            catalog.model_catalog()

    monkeypatch.setenv("LIVE_MODEL_CATALOG", str(empty_cat))
    monkeypatch.setattr(catalog, "list_model_endpoints", list)
    monkeypatch.setattr(catalog, "list_custom_models", lambda enabled_only=True: [])

    # validate_run_configuration legacy mismatch + selection_version mismatch + resolved mismatch
    base_cfg = models.configuration()
    with pytest.raises(GateError, match="Provider or model configuration changed"):
        catalog.validate_run_configuration({**base_cfg, "max_calls": 99})
    sel_cfg = {
        **base_cfg,
        "selection_version": 1,
        "roles": {role: {"provider": "openai", "model": "gpt-4.1"} for role in base_cfg["roles"]},
    }
    with monkeypatch.context() as p_diff:
        p_diff.setattr(catalog, "resolve_selection", lambda sel, cat, cur: {**sel_cfg, "max_calls": 999})
        with pytest.raises(GateError, match="Run configuration differs"):
            catalog.validate_run_configuration(sel_cfg)

    # validate_model_access: dedupe same choice, unsupported provider, httpx.HTTPError -> GateError
    with monkeypatch.context() as p_acc:
        p_acc.setattr(models.PROVIDERS["openai"], "check_access", lambda *a, **kw: None)
        catalog.validate_model_access(base_cfg)
    with pytest.raises(GateError, match="Unsupported provider"):
        catalog.validate_model_access({"roles": {"planner": {"provider": "unknown", "model": "m"}}})
    monkeypatch.setattr(
        models.PROVIDERS["openai"],
        "check_access",
        lambda *a, **kw: (_ for _ in ()).throw(httpx.ConnectError("down")),
    )
    with pytest.raises(GateError, match="Model access check unavailable"):
        catalog.validate_model_access(base_cfg)

    # models.py: post(>1MB), get_json(ok & >2MB), json_object non-dict
    class _FakeHTTPClient:
        def __init__(self, resp):
            self._resp = resp

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def post(self, *a, **k):
            return self._resp

        def get(self, *a, **k):
            return self._resp

    small_resp = SimpleNamespace(
        status_code=200, headers={}, content=b'{"ok":true}', json=lambda: {"ok": True}
    )
    monkeypatch.setattr(models.httpx, "Client", lambda **kw: _FakeHTTPClient(small_resp))
    assert models.get_json("https://api.openai.com/x", {}) == {"ok": True}
    big_resp = SimpleNamespace(status_code=200, headers={}, content=b"x" * 1_000_001, json=dict)
    monkeypatch.setattr(models.httpx, "Client", lambda **kw: _FakeHTTPClient(big_resp))
    with pytest.raises(GateError, match="exceeds pilot output"):
        models.post("https://api.openai.com/x", {}, {})
    very_big = SimpleNamespace(status_code=200, headers={}, content=b"x" * 2_000_001, json=dict)
    monkeypatch.setattr(models.httpx, "Client", lambda **kw: _FakeHTTPClient(very_big))
    with pytest.raises(GateError, match="exceeds size limit"):
        models.get_json("https://api.openai.com/x", {})
    with pytest.raises(GateError, match="must return a JSON object"):
        models.json_object("[]")

    # OpenAI / Anthropic / Gemini / OpenAICompatible check_access + list_models + error guards
    calls: list[str] = []
    monkeypatch.setattr(
        models,
        "get_json",
        lambda url, hdr: (
            calls.append(url)
            or {
                "data": [{"id": "gpt-4.1"}, {"id": " "}],
                "models": [
                    "skip",
                    {"name": "models/g1", "supportedGenerationMethods": ["embedContent"]},
                    {"name": "models/gemini-2.5", "supportedGenerationMethods": ["generateContent"]},
                ],
            }
        ),
    )
    monkeypatch.setattr(models, "assert_safe_resolved_host", lambda u: u.rstrip("/"))
    oa = models.OpenAIProvider()
    oa.check_access("gpt-4.1", "k")
    assert oa.list_models("k") == ["gpt-4.1"]
    an = models.AnthropicProvider()
    an.check_access("claude", "k")
    assert an.list_models("k") == ["gpt-4.1"]
    gm = models.GeminiProvider()
    gm.check_access("gemini-2.5", "k")
    assert gm.list_models("k") == ["gemini-2.5"]
    oc = models.OpenAICompatibleProvider()
    with pytest.raises(GateError, match="requires a registered base URL"):
        oc.generate(models.ModelRequest("m", "s", "u", 10), "k")
    with pytest.raises(GateError, match="requires a registered base URL"):
        oc.check_access("m", "k")
    with pytest.raises(GateError, match="requires a registered base URL"):
        oc.list_models("k")
    oc.check_access("gpt-4.1", "k", "https://compat.example.com/v1")
    with pytest.raises(GateError, match="was not listed"):
        oc.check_access("missing-model", "k", "https://compat.example.com/v1")
    assert oc.list_models("k", "https://compat.example.com/v1") == ["gpt-4.1"]

    # Anthropic bad blocks / Gemini incomplete & empty / OpenAICompatible refused
    monkeypatch.setattr(
        models,
        "post",
        lambda *a, **k: {"stop_reason": "end_turn", "content": [{"type": "image"}], "usage": {}},
    )
    with pytest.raises(GateError, match="Unexpected Anthropic content"):
        an.generate(models.ModelRequest("c", "s", "u", 10), "k")
    monkeypatch.setattr(models, "post", lambda *a, **k: {"candidates": [{"finishReason": "MAX_TOKENS"}]})
    with pytest.raises(GateError, match="incomplete or refused"):
        gm.generate(models.ModelRequest("g", "s", "u", 10), "k")
    monkeypatch.setattr(
        models, "post", lambda *a, **k: {"candidates": [{"finishReason": "STOP", "content": {"parts": []}}]}
    )
    with pytest.raises(GateError, match="Unexpected Gemini content"):
        gm.generate(models.ModelRequest("g", "s", "u", 10), "k")
    monkeypatch.setattr(
        models, "post", lambda *a, **k: {"choices": [{"finish_reason": "length", "message": {}}]}
    )
    with pytest.raises(GateError, match="incomplete or refused"):
        oc.generate(models.ModelRequest("m", "s", "u", 10, base_url="https://compat.example.com/v1"), "k")

    # _provider_file_secrets OSError + comment lines + _catalog_fallback_default invalid/missing-cred + effort env + openai_compatible credential hints + Model().complete errors
    unreadable_env = tmp_path / "dir_as_file"
    unreadable_env.mkdir()
    monkeypatch.setenv("SDLC_PROVIDERS_ENV_FILE", str(unreadable_env))
    # Also test readable file with comments
    comment_env = tmp_path / "providers.env"
    comment_env.write_text("# comment\nINVALID_LINE\nLIVE_COMPAT_LOCAL_API_KEY='compat-secret'\n")
    monkeypatch.setenv("SDLC_PROVIDERS_ENV_FILE", str(comment_env))
    assert models._provider_file_secrets()["LIVE_COMPAT_LOCAL_API_KEY"] == "compat-secret"
    with monkeypatch.context() as p_rt:
        p_rt.setattr(models.Path, "read_text", lambda self, *a, **k: (_ for _ in ()).throw(OSError("perm")))
        assert models._provider_file_secrets() == {}

    cat_fb = tmp_path / "fb.json"
    cat_fb.write_text(
        json.dumps(
            [
                {"provider": "bad", "model": ""},
                {"provider": "anthropic", "model": "claude-3"},
                {"provider": "openai", "model": "gpt-4.1"},
            ]
        )
    )
    monkeypatch.setenv("LIVE_MODEL_CATALOG", str(cat_fb))
    monkeypatch.delenv("LIVE_MODEL", raising=False)
    monkeypatch.delenv("LIVE_ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("LIVE_PLANNER_REASONING_EFFORT", "high")
    cfg_eff = models.configuration()
    assert cfg_eff["roles"]["planner"]["reasoning_effort"] == "high"
    cat_none = tmp_path / "none.json"
    cat_none.write_text(json.dumps([{"provider": "anthropic", "model": "claude-3"}]))
    monkeypatch.setenv("LIVE_MODEL_CATALOG", str(cat_none))
    assert models._catalog_fallback_default() is None
    with pytest.raises(GateError, match="Select a supported provider"):
        models.configuration()
    monkeypatch.setenv("LIVE_MODEL", "gpt-4.1")
    monkeypatch.delenv("LIVE_PLANNER_REASONING_EFFORT", raising=False)

    monkeypatch.setenv("LIVE_OPENAI_COMPATIBLE_API_KEY", "compat-global")
    assert models.credential("openai_compatible") == "compat-global"
    monkeypatch.delenv("LIVE_OPENAI_COMPATIBLE_API_KEY", raising=False)
    with pytest.raises(GateError, match="LIVE_COMPAT_MY_EP_API_KEY"):
        models.credential("openai_compatible", slot="my-ep", auth_required=True)

    with pytest.raises(GateError, match="reserved run budget"):
        models.Model().complete("planner", "x" * 33000, {"repository_policy": {"run_budget_cents": 100}})
    # Model().complete with _model_config, unknown role, oversized payload, transport error
    cfg_now = models.configuration()
    with pytest.raises(GateError, match="Unknown agent role"):
        models.Model().complete("bogus", "inst", {"_model_config": cfg_now})
    with pytest.raises(GateError, match="exceeds the approved limit"):
        models.Model().complete("planner", "inst", {"_model_config": cfg_now, "a": "x" * 200000})
    monkeypatch.setattr(
        models.PROVIDERS["openai"], "generate", lambda req, key: (_ for _ in ()).throw(ValueError("bad json"))
    )
    with pytest.raises(GateError, match="transport or JSON validation failed"):
        models.Model().complete("planner", "inst", {})


def test_live_policy_and_merge_all_branches(monkeypatch: pytest.MonkeyPatch) -> None:
    _reset_env_and_db(monkeypatch)
    # policy.py lines 99-100, 165, 168, 173, 217, 223-224
    with pytest.raises(GateError, match="invalid Python syntax"):
        policy.validate_repair(
            RepairChanges(
                summary="Valid summary message",
                diagnosis="Valid detailed diagnosis text",
                addressed_findings=["F-1"],
                files=[FileChange(path="src/a.py", content="def broken(")],
            ),
            1,
        )
    with pytest.raises(GateError, match="Test hooks cannot be generated"):
        policy.apply_changes(
            {},
            Changes(
                summary="Valid summary",
                files=[FileChange(path="src/task_tracker/conftest.py", content="x = 1\n")],
            ),
            "implementer",
        )
    with pytest.raises(GateError, match="exceed PR size limit"):
        policy.apply_changes(
            {},
            Changes(
                summary="Valid summary",
                files=[FileChange(path=f"src/task_tracker/big{i}.py", content="a" * 50000) for i in range(5)],
            ),
            "implementer",
        )
    large_base = {"src/task_tracker/base.py": "a" * 300_000}
    applied_large = policy.apply_changes(
        large_base,
        Changes(summary="Small PR", files=[FileChange(path="src/task_tracker/small.py", content="x = 1\n")]),
        "implementer",
    )
    assert "src/task_tracker/small.py" in applied_large
    with monkeypatch.context() as mp:
        mp.setattr(policy, "MAX_REPO_BYTES", 240_000)
        with pytest.raises(GateError, match="exceeds workspace size limit"):
            policy.validate_candidate_size(large_base, large_base)
    assert policy.content_digest({"a.py": "x"}) == hashlib.sha256(b'{"a.py": "x"}').hexdigest()
    with pytest.raises(GateError, match="Node acceptance tests are immutable"):
        policy.validate_acceptance_repair(
            {"a.spec.ts": "x"},
            Changes(summary="Valid summary", files=[FileChange(path="a.spec.ts", content="y")]),
            {"a.spec.ts"},
            [],
        )
    with pytest.raises(GateError, match="invalid syntax"):
        policy.validate_acceptance_repair(
            {"tests/t.py": "def f(): pass"},
            Changes(summary="Valid summary", files=[FileChange(path="tests/t.py", content="def (")]),
            {"tests/t.py"},
            [],
        )

    # merge.py lines 35-50, 64, 85, 94, 154, 174
    class MergeGH:
        def __init__(self, *, push=True, merged=False, merge_resp=None, parents_match=True):
            self.repo = "example/task-tracker-pilot"
            self._push = push
            self._merged = merged
            self._merge_resp = merge_resp if merge_resp is not None else {"merged": True, "sha": "m" * 40}
            self._parents_match = parents_match
            self.client = SimpleNamespace(
                get=lambda p: SimpleNamespace(
                    status_code=200 if self._push else 403, json=lambda: {"permissions": {"push": self._push}}
                )
            )

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def call(self, m, p, body=None):
            if p == "branches/main/protection":
                return {
                    "required_status_checks": {
                        "strict": True,
                        "checks": [{"context": merge.REQUIRED_CHECK, "app_id": 1}],
                    },
                    "enforce_admins": {"enabled": True},
                    "required_pull_request_reviews": {
                        "required_approving_review_count": 1,
                        "dismiss_stale_reviews": True,
                    },
                }
            if p == "git/ref/heads/main":
                return {"object": {"sha": "b" * 40}}
            if p.startswith("git/commits/"):
                return {
                    "sha": "b" * 40,
                    "tree": {"sha": "t" * 40},
                    "parents": [{"sha": "c" * 40}, {"sha": "b" * 40}] if self._parents_match else [],
                }
            if p.startswith("pulls/") and m == "GET":
                return {
                    "number": 9,
                    "merged": self._merged,
                    "merge_commit_sha": "mc" * 20,
                    "state": "open",
                    "draft": False,
                    "base": {"ref": "main", "repo": {"full_name": self.repo}},
                    "head": {"sha": "c" * 40, "repo": {"full_name": self.repo}},
                }
            if p.startswith("pulls/") and m == "PUT":
                return self._merge_resp
            return {}

        def base(self):
            return {"sha": "b" * 40, "tree": "t" * 40}

        def fresh(self, ctx):
            return None

    monkeypatch.setattr(merge, "GitHub", lambda: MergeGH(push=True))
    assert merge.capability()["ready"] is True
    monkeypatch.setattr(merge, "GitHub", lambda: MergeGH(push=False))
    assert merge.capability()["ready"] is False

    req = {
        "candidate": "c" * 40,
        "context": {
            "base": {"sha": "b" * 40},
            "merge_policy": {"mode": "automatic", "revision": 1},
            "profile": policy.profile(),
            "image": "sha256:" + "a" * 64,
            "model_config": models.configuration(),
            "plan": [],
            "requirement": "R",
            "criteria": ["C1"],
        },
        "pr": {"number": 9},
        "evidence": [
            {
                "kind": k,
                "candidate": "c" * 40,
                "status": "passed",
                **({"tests": 1} if k.endswith("tests") else {}),
            }
            for k in ("code_review", "security_review", "unit_tests", "regression_tests", "lint")
        ],
        "approved_plan": "bad",
        "plan_digest": "bad",
    }
    with pytest.raises(GateError, match="merged externally"):
        merge.reconcile(
            MergeGH(parents_match=False),
            req,
            {"merged": True, "merge_commit_sha": "mc" * 20, "head": {"sha": "c" * 40}},
        )

    monkeypatch.setattr(merge, "get_merge_policy", lambda: {"mode": "automatic", "revision": 1})
    monkeypatch.setattr(merge, "image_id", lambda: "sha256:" + "0" * 64)
    with pytest.raises(GateError, match="Approved execution image changed"):
        merge.inspect(MergeGH(), req)
    monkeypatch.setattr(merge, "image_id", lambda: "sha256:" + "a" * 64)
    with pytest.raises(GateError, match="differs from the approved plan"):
        merge.inspect(MergeGH(), req)

    monkeypatch.setattr(merge, "GitHub", lambda: MergeGH(merge_resp={"merged": False}))
    monkeypatch.setattr(merge, "inspect", lambda g, r: {"status": "eligible"})
    monkeypatch.setattr(merge, "get_merge_policy", lambda: {"mode": "manual", "revision": 2})
    with pytest.raises(GateError, match="Merge policy revoked"):
        merge.execute_merge(req)
    monkeypatch.setattr(merge, "get_merge_policy", lambda: {"mode": "automatic", "revision": 1})
    with pytest.raises(GateError, match="GitHub rejected the merge"):
        merge.execute_merge(req)


def test_live_providers_and_sandbox_all_branches(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    _reset_env_and_db(monkeypatch)
    # providers.py lines 20, 48, 51, 55-61, 74-78, 88, 125-187, 201, 208, 221-223, 236
    with monkeypatch.context() as p_tok:
        p_tok.delenv("LIVE_GITHUB_TOKEN", raising=False)
        with pytest.raises(GateError, match="LIVE_GITHUB_TOKEN"):
            providers.GitHub()

    gh = providers.GitHub()
    try:
        # Mock httpx client on gh
        responses: list = []
        gh.client = SimpleNamespace(
            request=lambda m, url, json=None: responses.pop(0),
            get=lambda url: responses.pop(0),
            close=lambda: None,
        )
        responses.append(SimpleNamespace(status_code=404, headers={}, is_error=True, is_redirect=False))
        assert gh.call("GET", "git/ref/x", missing=True) is None
        responses.append(SimpleNamespace(status_code=500, headers={}, is_error=True, is_redirect=False))
        with pytest.raises(GateError, match="GitHub GET operation failed"):
            gh.call("GET", "x")

        # issue() happy + PR error + oversized body
        responses.append(
            SimpleNamespace(
                status_code=200,
                headers={},
                is_error=False,
                is_redirect=False,
                json=lambda: {"number": 1, "pull_request": {"url": "https://gh/pr/1"}, "state": "open"},
            )
        )
        with pytest.raises(GateError, match="not a pull request"):
            gh.issue(1)
        responses.append(
            SimpleNamespace(
                status_code=200,
                headers={},
                is_error=False,
                is_redirect=False,
                json=lambda: {
                    "number": 1,
                    "state": "open",
                    "title": "T",
                    "body": "b" * 16001,
                    "html_url": "https://x",
                },
            )
        )
        with pytest.raises(GateError, match="size limit"):
            gh.issue(1)
        responses.append(
            SimpleNamespace(
                status_code=200,
                headers={},
                is_error=False,
                is_redirect=False,
                json=lambda: {
                    "number": 1,
                    "state": "open",
                    "title": "T",
                    "body": "Body",
                    "html_url": "https://x",
                },
            )
        )
        assert gh.issue(1)["number"] == 1

        # base() pinned mismatch + unknown baseline policy
        with scope({"branch": "main", "baseline_mode": "pinned", "approved_tree": "t" * 40}):
            responses.extend(
                [
                    SimpleNamespace(
                        status_code=200,
                        headers={},
                        is_error=False,
                        is_redirect=False,
                        json=lambda: {"object": {"sha": "c" * 40}},
                    ),
                    SimpleNamespace(
                        status_code=200,
                        headers={},
                        is_error=False,
                        is_redirect=False,
                        json=lambda: {"sha": "c" * 40, "tree": {"sha": "other-tree"}},
                    ),
                ]
            )
            with pytest.raises(GateError, match="onboarded tree"):
                gh.base()
        with scope({"branch": "main", "baseline_mode": "mystery"}):
            responses.extend(
                [
                    SimpleNamespace(
                        status_code=200,
                        headers={},
                        is_error=False,
                        is_redirect=False,
                        json=lambda: {"object": {"sha": "c" * 40}},
                    ),
                    SimpleNamespace(
                        status_code=200,
                        headers={},
                        is_error=False,
                        is_redirect=False,
                        json=lambda: {"sha": "c" * 40, "tree": {"sha": "t" * 40}},
                    ),
                ]
            )
            with pytest.raises(GateError, match="Unknown baseline policy"):
                gh.base()

        # files() errors: truncated tree, tree entry skipped, unselected skipped, bad mode, unsafe path, >240KB context, happy path
        responses.append(
            SimpleNamespace(
                status_code=200,
                headers={},
                is_error=False,
                is_redirect=False,
                json=lambda: {"truncated": True, "tree": []},
            )
        )
        with pytest.raises(GateError, match="tree size limit"):
            gh.files("t" * 40)
        responses.append(
            SimpleNamespace(
                status_code=200,
                headers={},
                is_error=False,
                is_redirect=False,
                json=lambda: {
                    "truncated": False,
                    "tree": [
                        {"path": "src/dir", "type": "tree"},
                        {"path": "random/unselected.txt", "type": "blob", "mode": "100644"},
                        {"path": "pyproject.toml", "type": "blob", "mode": "100755"},
                    ],
                },
            )
        )
        with pytest.raises(GateError, match="Unsupported source mode"):
            gh.files("t" * 40)
        responses.append(
            SimpleNamespace(
                status_code=200,
                headers={},
                is_error=False,
                is_redirect=False,
                json=lambda: {
                    "truncated": False,
                    "tree": [{"path": "src/../bad.py", "type": "blob", "mode": "100644", "size": 10}],
                },
            )
        )
        with pytest.raises(GateError, match="Unsafe source path"):
            gh.files("t" * 40)
        big_b64 = base64.b64encode(b"a" * 130000).decode()
        responses.extend(
            [
                SimpleNamespace(
                    status_code=200,
                    headers={},
                    is_error=False,
                    is_redirect=False,
                    json=lambda: {
                        "truncated": False,
                        "tree": [
                            {
                                "path": "src/a.py",
                                "type": "blob",
                                "mode": "100644",
                                "size": 130000,
                                "sha": "s1",
                            },
                            {
                                "path": "src/b.py",
                                "type": "blob",
                                "mode": "100644",
                                "size": 130000,
                                "sha": "s2",
                            },
                        ],
                    },
                ),
                SimpleNamespace(
                    status_code=200,
                    headers={},
                    is_error=False,
                    is_redirect=False,
                    json=lambda: {"content": big_b64},
                ),
                SimpleNamespace(
                    status_code=200,
                    headers={},
                    is_error=False,
                    is_redirect=False,
                    json=lambda: {"content": big_b64},
                ),
            ]
        )
        with monkeypatch.context() as mp:
            mp.setattr(policy, "MAX_REPO_BYTES", 240_000)
            with pytest.raises(GateError, match="exceeds workspace size limit"):
                gh.files("t" * 40)

        # archive() disallowed redirect, codeload redirect, error status, >MAX_STAGE_BYTES
        responses.append(
            SimpleNamespace(
                is_redirect=True, is_error=False, headers={"location": "https://evil.example/a.tgz"}
            )
        )
        with pytest.raises(GateError, match="redirect target disallowed"):
            gh.archive("a" * 40)
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz"):
            pass
        responses.append(
            SimpleNamespace(
                is_redirect=True,
                is_error=False,
                headers={"location": "https://codeload.github.com/o/r/tar.gz/x"},
            )
        )

        class _FakeCodeloadClient:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def get(self, url):
                return SimpleNamespace(
                    is_error=False, is_redirect=False, status_code=200, content=buf.getvalue()
                )

        monkeypatch.setattr(providers.httpx, "Client", lambda **kw: _FakeCodeloadClient())
        assert gh.archive("a" * 40) == buf.getvalue()
        responses.append(SimpleNamespace(is_redirect=False, is_error=True, status_code=502, headers={}))
        with pytest.raises(GateError, match="tarball download failed"):
            gh.archive("a" * 40)
        from sdlc_platform.live.staging import MAX_STAGE_BYTES

        responses.append(
            SimpleNamespace(
                is_redirect=False,
                is_error=False,
                status_code=200,
                headers={},
                content=b"x" * (MAX_STAGE_BYTES + 1),
            )
        )
        with pytest.raises(GateError, match="exceeds staging limit"):
            gh.archive("a" * 40)

        # fresh() recovery, external_ticket, base changed, issue changed; commit(); publish()
        monkeypatch.setattr("sdlc_platform.prs.recovery.validate_head", lambda g, rec, rc: None)
        monkeypatch.setattr("sdlc_platform.tickets.broker.fresh_ticket", lambda t: t)
        gh.base = lambda: {"sha": "b" * 40, "tree": "t" * 40}
        gh.issue = lambda n: {"digest": "d1"}
        gh.fresh(
            {
                "recovery": {"head": "a" * 40},
                "external_ticket": {"provider": "github"},
                "base": {"sha": "b" * 40},
                "issue": {"number": 1, "digest": "d1"},
            }
        )
        with pytest.raises(GateError, match="Ticket changed"):
            gh.fresh({"base": {"sha": "b" * 40}, "issue": {"number": 1, "digest": "other"}})

        # commit()
        responses.extend(
            [
                SimpleNamespace(
                    status_code=201,
                    headers={},
                    is_error=False,
                    is_redirect=False,
                    json=lambda: {"sha": "tree-new"},
                ),
                SimpleNamespace(
                    status_code=201,
                    headers={},
                    is_error=False,
                    is_redirect=False,
                    json=lambda: {"sha": "commit-new"},
                ),
            ]
        )
        assert (
            gh.commit(
                {"tree": "t" * 40, "sha": "b" * 40}, {"a.py": "x"}, "live-" + "a" * 36, "2026-12-08T00:00:00Z"
            )
            == "commit-new"
        )

        # publish() invalid run_id, branch mismatch, existing closed PR, new PR, PR head changed
        with pytest.raises(GateError, match="Invalid run branch identity"):
            gh.publish({}, "c" * 40, "bad-id", "T", "B")
        gh.fresh = lambda ctx: None
        responses.extend(
            [
                SimpleNamespace(
                    status_code=200, headers={}, is_error=False, is_redirect=False, json=lambda: None
                ),
                SimpleNamespace(status_code=201, headers={}, is_error=False, is_redirect=False, json=dict),
                SimpleNamespace(
                    status_code=200,
                    headers={},
                    is_error=False,
                    is_redirect=False,
                    json=lambda: [{"head": {"sha": "other"}, "state": "closed"}],
                ),
            ]
        )
        with pytest.raises(GateError, match="PR changed or closed"):
            gh.publish({}, "c" * 40, "live-00000000-0000-0000-0000-000000000001", "T", "B")

        # Note: missing=True returns None if 404; above json=None wasn't hit because status=200 returned None from .json().
        # Now publish when existing PR is open & sha != candidate raises at line 221 or line 236 on POST:
        responses.extend(
            [
                SimpleNamespace(status_code=404, headers={}, is_error=True, is_redirect=False),
                SimpleNamespace(status_code=201, headers={}, is_error=False, is_redirect=False, json=dict),
                SimpleNamespace(status_code=200, headers={}, is_error=False, is_redirect=False, json=list),
                SimpleNamespace(
                    status_code=201,
                    headers={},
                    is_error=False,
                    is_redirect=False,
                    json=lambda: {"number": 5, "html_url": "https://x", "head": {"sha": "wrong"}},
                ),
            ]
        )
        with pytest.raises(GateError, match="head changed during publication"):
            gh.publish({}, "c" * 40, "live-00000000-0000-0000-0000-000000000001", "T", "B")
    finally:
        gh.client = SimpleNamespace(close=lambda: None)
        gh.__exit__()

    # sandbox.py lines 19-27, 31-38, 43-68, 75, 149-154, 214-246, 249, 251, 262, 269-271
    monkeypatch.setattr(
        sandbox.subprocess, "run", lambda *a, **kw: (_ for _ in ()).throw(OSError("no docker"))
    )
    with pytest.raises(GateError, match="Docker is unavailable"):
        sandbox.docker("ps")
    monkeypatch.setattr(sandbox.subprocess, "run", lambda *a, **kw: SimpleNamespace(returncode=1, stdout=""))
    with pytest.raises(GateError, match="Docker operation failed"):
        sandbox.docker("ps")

    with pytest.raises(GateError, match="Unsafe sandbox"):
        sandbox.write_files(tmp_path / "bad_wf", {"../evil.py": "x"})

    monkeypatch.setattr(
        sandbox.subprocess, "run", lambda *a, **kw: SimpleNamespace(returncode=0, stdout="ok")
    )
    assert sandbox.docker("ps", check=False).returncode == 0
    with scope({"sandbox_image": "bad"}), pytest.raises(GateError, match="immutable stack-specific"):
        sandbox.image_id()
    monkeypatch.setattr(
        sandbox, "docker", lambda *a, **kw: SimpleNamespace(returncode=0, stdout="sha256:" + "b" * 64)
    )
    assert sandbox.image_id().startswith("sha256:")

    # sandbox.execute(): non-blocking selector/read mock for EOF, empty select continue + deadline, >400KB + kill
    with monkeypatch.context() as p_exec:
        sel_events: list = []
        read_chunks: list[bytes] = []

        class _FakeSel:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def register(self, fileobj, events):
                return None

            def select(self, timeout=None):
                return sel_events.pop(0) if sel_events else [1]

        p_exec.setattr(sandbox.selectors, "DefaultSelector", _FakeSel)
        p_exec.setattr(sandbox.os, "read", lambda fd, n: read_chunks.pop(0) if read_chunks else b"")

        # Case 1: empty select once (hits line 56 `continue`), then chunk + EOF
        sel_events[:] = [[], [1], [1]]
        read_chunks[:] = [b'{"ok":true}', b""]
        p1 = SimpleNamespace(
            stdout=SimpleNamespace(fileno=lambda: 1, close=lambda: None),
            poll=lambda: 0,
            kill=lambda: None,
            wait=lambda timeout=None: 0,
        )
        p_exec.setattr(sandbox.subprocess, "Popen", lambda *a, **k: p1)
        assert sandbox.execute("c1") == (0, b'{"ok":true}')

        # Case 2: output > 400KB triggers kill() and GateError
        sel_events.clear()
        read_chunks[:] = [b"x" * 100001] * 5
        killed = {"k": False}
        p2 = SimpleNamespace(
            stdout=SimpleNamespace(fileno=lambda: 1, close=lambda: None),
            poll=lambda: None,
            kill=lambda: killed.__setitem__("k", True),
            wait=lambda timeout=None: 0,
        )
        p_exec.setattr(sandbox.subprocess, "Popen", lambda *a, **k: p2)
        with pytest.raises(GateError, match="output exceeds limit"):
            sandbox.execute("c2")
        assert killed["k"] is True

        # Case 3: deadline exceeded on monotonic clock
        mono = {"t": 0.0}
        p_exec.setattr(
            sandbox.time, "monotonic", lambda: mono.__setitem__("t", mono["t"] + 1000.0) or mono["t"]
        )
        with pytest.raises(GateError, match="execution deadline"):
            sandbox.execute("c3")

    # verify(): normalize validation errors, code_check_failed, incomplete evidence, contradicting exit, baseline short/failure, cleanup failure
    from sdlc_platform.stacks import PYTHON, get_adapter

    py_spec = get_adapter(PYTHON)
    monkeypatch.setattr(
        sandbox,
        "docker",
        lambda *a, **kw: SimpleNamespace(
            returncode=1 if a[0] in ("rm", "image") else 0, stdout="sha256:" + "e" * 64
        ),
    )
    with scope(
        {
            "registry_revision": 1,
            "baseline_tests": 1,
            "lint_command": list(py_spec.default_lint_command),
            "test_command": list(py_spec.default_test_command),
        }
    ):
        monkeypatch.setattr(
            sandbox,
            "execute",
            lambda n, *, formatter_input: (0, json.dumps({"files": {"a.py": "x\n"}}).encode()),
        )
        assert sandbox.verify({"a.py": "x"}, {"a.py": "x"}, "c" * 40, normalize=True) == {"a.py": "x\n"}

        monkeypatch.setattr(
            sandbox, "execute", lambda n, *, formatter_input: (0, json.dumps({"files": "bad"}).encode())
        )
        with pytest.raises(GateError, match="invalid files"):
            sandbox.verify({"a.py": "x"}, {"a.py": "x"}, "c" * 40, normalize=True)

        monkeypatch.setattr(
            sandbox,
            "execute",
            lambda n, *, formatter_input: (
                0,
                json.dumps({"files": {"a.py": "changed", "README.md": "touched"}}).encode(),
            ),
        )
        with pytest.raises(GateError, match="protected files"):
            sandbox.verify(
                {"a.py": "x", "README.md": "orig"},
                {"a.py": "x", "README.md": "orig"},
                "c" * 40,
                normalize=True,
            )

        monkeypatch.setattr(
            sandbox,
            "execute",
            lambda n, *, formatter_input: (1, json.dumps({"files": {"a.py": "x"}, "issues": []}).encode()),
        )
        with pytest.raises(GateError, match="without actionable diagnostics"):
            sandbox.verify({"a.py": "x"}, {"a.py": "x"}, "c" * 40, normalize=True)

        monkeypatch.setattr(
            sandbox,
            "execute",
            lambda n, *, formatter_input: (
                1,
                json.dumps({"files": {"a.py": "x"}, "issues": [{"path": "missing.py"}]}).encode(),
            ),
        )
        with pytest.raises(GateError, match="invalid issue metadata"):
            sandbox.verify({"a.py": "x"}, {"a.py": "x"}, "c" * 40, normalize=True)

        monkeypatch.setattr(
            sandbox,
            "execute",
            lambda n, *, formatter_input: (
                1,
                json.dumps(
                    {
                        "files": {"a.py": "y"},
                        "issues": [{"path": "a.py", "code": "E501", "line": 1, "column": 1}],
                    }
                ).encode(),
            ),
        )
        with pytest.raises(sandbox.CodeCheckError):
            sandbox.verify({"a.py": "x"}, {"a.py": "x"}, "c" * 40, normalize=True)

        # verify non-normalize errors: incomplete evidence, code=1 contradicting passed, baseline count short
        monkeypatch.setattr(
            sandbox, "execute", lambda n: (0, json.dumps([{"kind": "lint", "status": "passed"}]).encode())
        )
        with pytest.raises(GateError, match="evidence incomplete"):
            sandbox.verify({"a.py": "x"}, {"a.py": "x"}, "c" * 40, normalize=False)

        all_passed = [
            {"kind": "unit_tests", "status": "passed", "tests": 1},
            {"kind": "regression_tests", "status": "passed", "tests": 1},
            {"kind": "lint", "status": "passed"},
        ]
        monkeypatch.setattr(sandbox, "execute", lambda n: (1, json.dumps(all_passed).encode()))
        with pytest.raises(GateError, match="contradicts passing evidence"):
            sandbox.verify({"a.py": "x"}, {"a.py": "x"}, "c" * 40, normalize=False)

        short_base = [
            {"kind": "unit_tests", "status": "passed", "tests": 0},
            {"kind": "regression_tests", "status": "failed", "tests": 0},
            {"kind": "lint", "status": "passed"},
        ]
        monkeypatch.setattr(sandbox, "execute", lambda n: (1, json.dumps(short_base).encode()))
        monkeypatch.setattr(
            sandbox,
            "docker",
            lambda *a, **kw: (
                (_ for _ in ()).throw(GateError("rm err"))
                if a[:2] in {("rm", "-f"), ("image", "rm")}
                else SimpleNamespace(returncode=0, stdout="sha256:" + "e" * 64)
            ),
        )
        ev = sandbox.verify({"a.py": "x"}, {"a.py": "x"}, "c" * 40, normalize=False)
        assert ev[0]["status"] == "failed"


def test_live_activities_and_worker_all_branches(monkeypatch: pytest.MonkeyPatch) -> None:
    _reset_env_and_db(monkeypatch)
    # guarded decorator with registry lookup, scope, activity error return & raised exception
    monkeypatch.setattr(activities.activity, "in_activity", lambda: True)
    monkeypatch.setattr(
        activities.activity,
        "info",
        lambda: SimpleNamespace(workflow_id="wf-1", workflow_run_id="wr-1", activity_id="act-1", attempt=1),
    )
    monkeypatch.setenv("SDLC_REPOSITORY_REGISTRY", "1")
    monkeypatch.setattr(
        "sdlc_platform.repositories.store.execution",
        lambda r, ready=True: {
            "repository": r,
            "registry_revision": 1,
            "branch": "main",
            "stack": "python-ruff",
            "lint_command": ["ruff", "check", "."],
            "test_command": ["pytest"],
            "approved_tree": "t" * 40,
            "policy_tree": "t" * 40,
            "baseline_tests": 1,
            "sandbox_image": "sha256:" + "a" * 64,
            "max_completion_tokens": 1200,
            "max_calls": 7,
            "max_repairs": 2,
            "max_context_bytes": 180000,
        },
    )
    monkeypatch.setattr("sdlc_platform.repositories.context.require_ready", lambda: None)

    @activities.guarded
    def err_act(req):
        return {"error": "bad thing"}

    res_err = err_act({})
    assert "[diagnostic:" in res_err["error"]

    @activities.guarded
    def boom_act(req):
        raise ValueError("secret boom")

    with pytest.raises(activities.ApplicationError):
        boom_act({})

    monkeypatch.setenv("SDLC_REPOSITORY_REGISTRY", "0")
    monkeypatch.setattr(activities.activity, "in_activity", lambda: False)

    # model_context with recovery & non-python stack
    mc = activities.model_context(
        {
            "recovery": {"parent_id": "p1"},
            "profile": {
                "stack_adapter": "node-typescript",
                "registry_revision": 1,
                "repository": "example/task-tracker-pilot",
            },
            "task_contract": "node-feature-v1",
            "model_config": models.configuration(),
            "base": {"sha": "b" * 40},
            "files": {},
            "requirement": "R",
            "criteria": ["C1"],
        }
    )
    assert "recovery" in mc and "state_and_unicode_guidance" not in mc

    # live_prepare branches: automatic merge mismatch/not-ready, external ticket invalid readiness / intake mismatch, planner invalid contract
    monkeypatch.setattr(
        "sdlc_platform.storage.get_merge_policy", lambda: {"mode": "automatic", "revision": 1}
    )
    with pytest.raises(activities.ApplicationError, match="Merge policy changed"):
        activities.live_prepare({"_merge_policy": {"mode": "automatic", "revision": 0}})
    monkeypatch.setattr(
        "sdlc_platform.live.merge.capability", lambda: {"ready": False, "reason": "no checks"}
    )
    with pytest.raises(activities.ApplicationError, match="no checks"):
        activities.live_prepare({"_merge_policy": {"mode": "automatic", "revision": 1}})

    # external ticket readiness failure & automatic authorization mismatch
    bad_ext = {
        "provider": "github",
        "external_id": "1",
        "display_id": "#1",
        "title": "x",
        "body": "short",
        "labels": [],
        "url": "https://x",
        "updated_at": "2026-12-08T00:00:00Z",
        "repository": "example/task-tracker-pilot",
        "open": True,
        "content_digest": "a" * 64,
    }
    monkeypatch.setattr(
        "sdlc_platform.tickets.broker.fresh_ticket", lambda v: SimpleNamespace(**v, acceptance_criteria=[])
    )
    monkeypatch.setattr("sdlc_platform.tickets.models.readiness", lambda t: {"ready": False})
    with pytest.raises(activities.ApplicationError, match="deterministic readiness"):
        activities.live_prepare({"_external_ticket": bad_ext})

    monkeypatch.setattr("sdlc_platform.tickets.models.readiness", lambda t: {"ready": True})
    monkeypatch.setattr(
        "sdlc_platform.tickets.store.config",
        lambda: {"mode": "manual_only", "revision": 1, "trigger_label": "ready"},
    )
    with pytest.raises(activities.ApplicationError, match="trigger authorization changed"):
        activities.live_prepare(
            {"_external_ticket": bad_ext, "_intake_automatic": True, "_intake_config_revision": 1}
        )

    # Happy path up to intake re-check failure & invalid planner contract
    monkeypatch.setattr(activities, "validate_run_configuration", lambda c: None)
    monkeypatch.setattr(activities, "validate_model_access", lambda c: None)
    monkeypatch.setattr(activities, "image_id", lambda: "sha256:" + "a" * 64)

    class FakePrepGH:
        def __enter__(self):
            return SimpleNamespace(
                base=lambda: {"sha": "b" * 40, "tree": "t" * 40},
                files=lambda t: {"pyproject.toml": "x=1\n"},
                issue=lambda n: {"title": "T", "body": "B"},
                fresh=lambda c: None,
                commit=lambda b, ch, rid, ts: "c" * 40,
                publish=lambda ctx, c, rid, t, b: {"number": 10},
            )

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(activities, "GitHub", FakePrepGH)
    monkeypatch.setattr(
        activities,
        "verify",
        lambda f, b, c, normalize=False: [
            {"kind": k, "status": "passed", "candidate": c, **({"tests": 1} if k.endswith("tests") else {})}
            for k in ("unit_tests", "regression_tests", "lint")
        ],
    )
    cfg_calls = {"n": 0}

    def flip_intake():
        cfg_calls["n"] += 1
        return (
            {"mode": "auto_plan_on_ready_label", "revision": 1, "trigger_label": "ready"}
            if cfg_calls["n"] == 1
            else {"mode": "manual_only", "revision": 2, "trigger_label": "ready"}
        )

    monkeypatch.setattr("sdlc_platform.tickets.store.config", flip_intake)
    monkeypatch.setattr(activities, "profile", lambda: {**policy.profile(), "manifest_hashes": {}})
    ext_ready = {**bad_ext, "labels": ["ready"]}
    with pytest.raises(activities.ApplicationError, match="before paid planning"):
        activities.live_prepare(
            {
                "_external_ticket": ext_ready,
                "_intake_automatic": True,
                "_intake_config_revision": 1,
                "requirement": "R",
                "criteria": ["C1"],
            }
        )

    monkeypatch.setattr(activities.activity, "in_activity", lambda: True)
    monkeypatch.setattr(
        activities.activity,
        "info",
        lambda: SimpleNamespace(workflow_id="wf-1", workflow_run_id="wr-1", activity_id="act-1", attempt=1),
    )
    monkeypatch.setattr(activities.tracing, "ensure_root_run", lambda *a, **kw: None)
    monkeypatch.setattr(activities.Model, "complete", lambda s, r, i, c: ({"steps": []}, {"role": r}))
    prep_bad = activities.live_prepare(
        {
            "issue_number": 1,
            "_merge_policy": {"mode": "manual", "revision": 0},
            "title": "T",
            "requirement": "R",
            "criteria": ["C1"],
        }
    )
    assert "invalid plan contract" in prep_bad["error"]

    # Happy live_prepare with _recovery (hits lines 223 & 282)
    monkeypatch.setattr(
        "sdlc_platform.prs.recovery.prepare", lambda gh, rec, b: {"parent_id": "p1", "head": "h" * 40}
    )
    monkeypatch.setattr(
        activities.Model,
        "complete",
        lambda s, r, i, c: (
            {
                "steps": ["Implement step"],
                "risks": ["Low risk item"],
                "acceptance_tests": [{"criterion_id": "AC-1", "tests": ["Verify behavior"]}],
                "questions": [],
            },
            {"role": r},
        ),
    )
    prep_ok = activities.live_prepare(
        {
            "_recovery": {"parent_id": "p1"},
            "_merge_policy": {"mode": "manual", "revision": 0},
            "title": "T",
            "requirement": "R",
            "criteria": ["C1"],
        }
    )
    assert "error" not in prep_ok and prep_ok["context"]["recovery"]["parent_id"] == "p1"
    monkeypatch.setattr(activities.activity, "in_activity", lambda: False)
    monkeypatch.setattr(activities, "profile", policy.profile)

    # live_implement / live_test_author / live_preflight policy mismatch & branches
    bad_ctx = {
        "profile": {"other": 1},
        "image": "sha256:" + "a" * 64,
        "base": {"sha": "b" * 40},
        "files": {},
        "criteria": ["C1"],
        "model_config": models.configuration(),
    }
    with pytest.raises(activities.ApplicationError, match="reapprove"):
        activities.live_implement(bad_ctx)
    good_ctx = {
        "profile": policy.profile(),
        "image": "sha256:" + "a" * 64,
        "base": {"sha": "b" * 40},
        "files": {"tests/test_acceptance_documentation_contract.py": "x"},
        "requirement": "R",
        "criteria": ["C1"],
        "model_config": models.configuration(),
        "task_contract": "create-task-v1",
    }
    monkeypatch.setattr(activities, "GitHub", FakePrepGH)
    monkeypatch.setattr(
        activities.Model,
        "complete",
        lambda s, r, i, c: (
            {
                "summary": "Added code and test files",
                "files": [
                    {"path": "src/task_tracker/a.py", "content": "x = 1\n"},
                    {"path": "tests/test_a.py", "content": "def test_a(): pass\n"},
                ],
            },
            {"role": r},
        ),
    )
    assert "files" in activities.live_implement(good_ctx)
    with monkeypatch.context() as mp:
        mp.setattr(
            activities.Model, "complete", lambda s, r, i, c: ({"summary": "", "files": []}, {"role": r})
        )
        bad_impl_schema = activities.live_implement(good_ctx)
        assert "violates the schema" in bad_impl_schema["error"]
    with pytest.raises(activities.ApplicationError, match="Reserved documentation"):
        activities.live_test_author({"context": good_ctx, "files": good_ctx["files"]})

    manifests = {path: "pinned" for path in good_ctx["profile"]["manifest_hashes"]}
    good_ctx_no_doc = {**good_ctx, "files": {"src/task_tracker/a.py": "x=1\n"}}
    staged_ctx = {**good_ctx_no_doc, "files": {**manifests, **good_ctx_no_doc["files"]}}
    with pytest.raises(activities.ApplicationError, match="approve a new run"):
        activities.live_preflight({"context": bad_ctx, "files": {}})
    monkeypatch.setattr(activities, "verify", lambda f, b, c, normalize=False: f)
    assert activities.live_preflight({"context": staged_ctx, "files": staged_ctx["files"]})["issues"] == []

    # repair_feedback >40, live_repair bad policy/size, live_test_repair all paths
    with pytest.raises(GateError, match="Too many distinct"):
        activities.repair_feedback([{"kind": "unit_tests"} for _ in range(41)], {})
    with pytest.raises(activities.ApplicationError, match="approve a new run"):
        activities.live_repair({"context": bad_ctx, "failures": [], "files": {}, "protected_tests": []})
    # Repair > 240000 bytes (also exercises node append_guidance_to_repair line 479)
    monkeypatch.setattr(
        activities.Model,
        "complete",
        lambda s, r, i, c: (
            {
                "summary": "Valid summary text",
                "diagnosis": "Valid diagnosis message long enough",
                "addressed_findings": ["F-1"],
                "files": [{"path": "src/task_tracker/a.py", "content": "x = 2\n"}],
            },
            {"role": r},
        ),
    )
    node_repair_profile = {
        **policy.profile(),
        "stack_adapter": "node-typescript",
        "lint_command": ["npx", "eslint", "."],
        "test_command": ["npm", "test"],
    }
    huge_files = {"src/task_tracker/huge.py": "z" * 240000}
    with scope(node_repair_profile):
        rep_big = activities.live_repair(
            {
                "context": {**good_ctx_no_doc, "profile": node_repair_profile},
                "failures": [{"kind": "unit_tests"}],
                "files": huge_files,
                "protected_tests": [],
            }
        )
    assert "Repair rejected:" in rep_big["error"]
    assert "exceed PR size limit" in rep_big["error"]
    with monkeypatch.context() as mp:
        mp.setattr(activities.Model, "complete", lambda s, r, i, c: ({"summary": ""}, {"role": r}))
        with scope(node_repair_profile):
            rep_bad = activities.live_repair(
                {
                    "context": {**good_ctx_no_doc, "profile": node_repair_profile},
                    "failures": [{"kind": "unit_tests"}],
                    "files": good_ctx_no_doc["files"],
                    "protected_tests": [],
                }
            )
        assert "schema or protected-file policy" in rep_bad["error"]

    # live_test_repair: disallowed stack, profile mismatch, bad failures, valid & >240KB
    node_ctx = {**good_ctx_no_doc, "profile": {**policy.profile(), "stack_adapter": "node-typescript"}}
    with pytest.raises(activities.ApplicationError, match="immutable"):
        activities.live_test_repair({"context": node_ctx})
    with pytest.raises(activities.ApplicationError, match="approve a new run"):
        activities.live_test_repair({"context": bad_ctx})
    with pytest.raises(activities.ApplicationError, match="explicit lint findings"):
        activities.live_test_repair({"context": good_ctx_no_doc, "failures": [], "protected_tests": []})
    monkeypatch.setattr(
        activities.Model,
        "complete",
        lambda s, r, i, c: (
            {
                "summary": "Valid lint repair summary",
                "diagnosis": "Fix undefined name in test",
                "addressed_findings": ["F-1"],
                "files": [
                    {"path": "tests/test_gen.py", "content": "def test_ok():\n    x = 1\n    assert x == 1\n"}
                ],
            },
            {"role": r},
        ),
    )
    tr_ok = activities.live_test_repair(
        {
            "context": good_ctx_no_doc,
            "failures": [{"path": "tests/test_gen.py", "code": "F821", "line": 3, "column": 12}],
            "files": {"tests/test_gen.py": "def test_ok():\n    x = 1\n    assert undef == 1\n"},
            "protected_tests": ["tests/test_gen.py"],
        }
    )
    assert "files" in tr_ok
    tr_huge = activities.live_test_repair(
        {
            "context": good_ctx_no_doc,
            "failures": [{"path": "tests/test_gen.py", "code": "F821", "line": 3, "column": 12}],
            "files": {
                "tests/test_gen.py": "def test_ok():\n    x = 1\n    assert undef == 1\n",
                "src/task_tracker/other.py": "q" * 240000,
            },
            "protected_tests": ["tests/test_gen.py"],
        }
    )
    assert "Acceptance repair rejected:" in tr_huge["error"]
    with monkeypatch.context() as mp:
        mp.setattr(activities.Model, "complete", lambda s, r, i, c: ({"summary": ""}, {"role": r}))
        tr_bad = activities.live_test_repair(
            {
                "context": good_ctx_no_doc,
                "failures": [{"path": "tests/test_gen.py", "code": "F821", "line": 3, "column": 12}],
                "files": {"tests/test_gen.py": "def test_ok():\n    x = 1\n    assert undef == 1\n"},
                "protected_tests": ["tests/test_gen.py"],
            }
        )
        assert "human review required" in tr_bad["error"]

    # live_seal no changes & happy, live_tests bad image, live_review unknown kind / retrieval / criteria mismatch, live_publish & merge wrappers
    with pytest.raises(activities.ApplicationError, match="No changes produced"):
        activities.live_seal(
            {"context": staged_ctx, "files": staged_ctx["files"], "run_id": "r1", "timestamp": "t"}
        )
    assert (
        activities.live_seal(
            {
                "context": staged_ctx,
                "files": {**staged_ctx["files"], "src/task_tracker/b.py": "y = 1\n"},
                "run_id": "r1",
                "timestamp": "t",
            }
        )["candidate"]
        == "c" * 40
    )
    with pytest.raises(activities.ApplicationError, match="Sandbox image differs"):
        activities.live_tests({"context": {**good_ctx_no_doc, "image": "sha256:" + "0" * 64}})
    with pytest.raises(activities.ApplicationError, match="Unknown review role"):
        activities.live_review({"kind": "other"})
    monkeypatch.setattr(
        activities.Model,
        "complete",
        lambda s, r, i, c: (
            {"status": "passed", "summary": "ok", "findings": [], "criteria": ["AC-1"]},
            {"role": r},
        ),
    )
    rev_inc = activities.live_review(
        {
            "kind": "code_review",
            "candidate": "c" * 40,
            "files": {"src/task_tracker/a.py": "x=2\n"},
            "context": {**good_ctx_no_doc, "criteria": ["C1", "C2"], "retrieval_enabled": True},
        }
    )
    assert rev_inc["evidence"]["status"] == "inconclusive"

    # live_publish normal + recovery + merge wrappers
    monkeypatch.setattr(activities, "validate_run_configuration", lambda c: None)
    with pytest.raises(activities.ApplicationError, match="publication blocked"):
        activities.live_publish({"context": bad_ctx})
    with pytest.raises(activities.ApplicationError, match="missing or failed"):
        activities.live_publish({"context": good_ctx_no_doc, "evidence": [], "candidate": "c" * 40})
    good_ev = [
        {
            "kind": k,
            "candidate": "c" * 40,
            "status": "passed",
            **({"tests": 1} if k.endswith("tests") else {}),
        }
        for k in ("code_review", "security_review", "unit_tests", "regression_tests", "lint")
    ]
    with pytest.raises(activities.ApplicationError, match="Recovery plan approval"):
        activities.live_publish(
            {
                "context": {**good_ctx_no_doc, "recovery": {"parent_id": "p"}},
                "evidence": good_ev,
                "candidate": "c" * 40,
                "plan_digest": "wrong",
            }
        )

    monkeypatch.setattr(
        "sdlc_platform.live.providers.GitHub.publish", lambda s, ctx, c, rid, t, b: {"number": 10}
    )
    assert (
        activities.live_publish(
            {
                "context": good_ctx_no_doc,
                "evidence": good_ev,
                "candidate": "c" * 40,
                "run_id": "live-1",
                "title": "T",
                "plan_digest": "d",
            }
        )["number"]
        == 10
    )
    monkeypatch.setattr("sdlc_platform.live.task_contracts.approval_digest", lambda ctx: "d")
    monkeypatch.setattr("sdlc_platform.prs.recovery.publish", lambda g, ctx, c: {"number": 11})
    assert (
        activities.live_publish(
            {
                "context": {**good_ctx_no_doc, "recovery": {"parent_id": "p"}},
                "evidence": good_ev,
                "candidate": "c" * 40,
                "run_id": "live-1",
                "title": "T",
                "plan_digest": "d",
            }
        )["number"]
        == 11
    )

    monkeypatch.setattr("sdlc_platform.live.merge.capability", lambda: {"ready": True})
    monkeypatch.setattr("sdlc_platform.live.merge.check_merge", lambda r: {"status": "pending"})
    monkeypatch.setattr("sdlc_platform.live.merge.execute_merge", lambda r: {"status": "merged"})
    assert activities.live_merge_capability({})["ready"] is True
    assert activities.live_merge_check({})["status"] == "pending"
    assert activities.live_merge_execute({})["status"] == "merged"

    # worker.py lines 47, 52, 62-67, 94-95, 105-148
    with monkeypatch.context() as pm:
        pm.delenv("LIVE_GITHUB_TOKEN", raising=False)
        assert worker.readiness()["ready"] is False
    monkeypatch.setattr(worker, "model_catalog", lambda: {"options": [{"available": False}], "defaults": {}})
    assert "provider key" in worker.readiness()["reason"]
    monkeypatch.setattr(worker, "model_catalog", lambda: {"options": [{"available": True}], "defaults": {}})
    monkeypatch.setenv("LIVE_NODE_SANDBOX_IMAGE", "bad")
    img_calls = {"n": 0}

    def _fail_first_img():
        img_calls["n"] += 1
        if img_calls["n"] == 1:
            raise GateError("bad python image")
        return "sha256:" + "a" * 64

    monkeypatch.setattr(worker, "image_id", _fail_first_img)
    assert worker.readiness()["ready"] is False
    # Succeed on line 53 (python), fail inside stack_runtimes loop (lines 66-67)
    img_calls["n"] = 0

    def _fail_stack_img():
        img_calls["n"] += 1
        if img_calls["n"] > 1:
            raise GateError("bad node stack image")
        return "sha256:" + "a" * 64

    monkeypatch.setattr(worker, "image_id", _fail_stack_img)
    assert worker.readiness()["stack_runtimes"]["node-typescript"] == "unavailable"

    monkeypatch.setattr(worker, "image_id", lambda: "sha256:" + "a" * 64)
    monkeypatch.setattr(
        "sdlc_platform.operations.disk", lambda *a: (_ for _ in ()).throw(OSError("disk err"))
    )
    assert "Disk probe" in worker.readiness()["reason"]

    # heartbeat() + main()
    monkeypatch.setattr(
        worker, "prune_diagnostics", lambda: (_ for _ in ()).throw(RuntimeError("prune fail"))
    )
    monkeypatch.setattr(worker, "readiness", lambda: {"ready": True})
    monkeypatch.setattr(worker, "runner_health", lambda r: None)
    with monkeypatch.context() as p_hb:
        p_hb.setattr(worker.asyncio, "sleep", lambda _s: (_ for _ in ()).throw(asyncio.CancelledError()))
        with pytest.raises(asyncio.CancelledError):
            asyncio.run(worker.heartbeat())

    async def fake_connect(addr):
        return SimpleNamespace()

    class FakeWorkerCM:
        def __init__(self, *a, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

    async def noop_async(*a):
        return None

    monkeypatch.setattr(worker.Client, "connect", fake_connect)
    monkeypatch.setattr(worker, "Worker", FakeWorkerCM)
    monkeypatch.setattr(worker, "save_diagnostic", lambda ev: None)
    monkeypatch.setattr(worker, "heartbeat", noop_async)
    monkeypatch.setattr(worker, "intake_loop", noop_async)
    monkeypatch.setattr(worker, "backlog_loop", noop_async)
    monkeypatch.setattr(worker, "reconciliation_loop", noop_async)
    asyncio.run(worker.main())


def test_live_workflow_all_branches(monkeypatch: pytest.MonkeyPatch) -> None:
    now_ref = {"t": datetime(2026, 12, 8, 0, 0, tzinfo=UTC)}

    class LockCtx:
        async def __aenter__(self):
            return None

        async def __aexit__(self, *a):
            return False

    class FakeWF:
        @staticmethod
        def info():
            return SimpleNamespace(workflow_id="live-wf-1")

        @staticmethod
        def now():
            return now_ref["t"]

        @staticmethod
        def patched(name: str):
            return True

        @staticmethod
        def all_handlers_finished():
            return True

    # Test snapshot empty & populated, persist, act(require_manual_merge)
    monkeypatch.setattr(live_workflow, "workflow", FakeWF)
    wf = live_workflow.LiveWorkflow()
    assert wf.snapshot() == {}

    async def noop_exec(*a, **kw):
        return {"ok": True}

    FakeWF.execute_activity = staticmethod(noop_exec)
    wf.s = live_workflow.new_state(
        "live-wf-1", {"title": "T", "requirement": "R", "criteria": ["C1"], "scenario": "live", "budget": 7}
    )
    wf.s["model_usage"] = []
    wf.s["pr"] = {"number": 1}
    wf.s["evidence"] = [
        {
            "kind": k,
            "candidate": "c" * 40,
            "status": "passed",
            **({"tests": 1} if k.endswith("tests") else {}),
        }
        for k in ("code_review", "security_review", "unit_tests", "regression_tests", "lint")
    ]
    wf.s["approved_plan"] = "d1"
    wf.s["plan_digest"] = "d1"
    wf.s["state"] = "awaiting_checks"
    act_res = asyncio.run(
        wf.act(
            {"command_id": "cmd-mm", "expected_revision": wf.s["revision"], "action": "require_manual_merge"}
        )
    )
    assert act_res["status"] == "applied" and wf.manual_merge_requested is True
    assert wf.snapshot()["id"] == "live-wf-1"

    # finish_merge: eligible->merged, pending->timeout, manual_merge_requested
    wf_m = live_workflow.LiveWorkflow()
    wf_m.s = {**wf.s}
    calls_m = {"n": 0}

    async def merge_exec(name, val, **kw):
        calls_m["n"] += 1
        if name == "live_merge_check":
            return {"status": "pending", "reason": "pending"} if calls_m["n"] == 1 else {"status": "eligible"}
        return {"status": "merged", "sha": "m" * 40}

    FakeWF.execute_activity = staticmethod(merge_exec)

    async def wait_step(cond, timeout=None):
        raise TimeoutError

    FakeWF.wait_condition = staticmethod(wait_step)
    asyncio.run(wf_m.finish_merge({}, {}))
    assert wf_m.s["state"] == "merged"

    # finish_merge timeout -> needs_attention & manual_merge_requested inside loop
    wf_to = live_workflow.LiveWorkflow()
    wf_to.s = {**wf.s}

    async def pending_exec(name, val, **kw):
        return {"status": "pending", "reason": "waiting"}

    async def advance_wait(cond, timeout=None):
        now_ref["t"] += timedelta(minutes=31)
        raise TimeoutError

    FakeWF.execute_activity = staticmethod(pending_exec)
    FakeWF.wait_condition = staticmethod(advance_wait)
    asyncio.run(wf_to.finish_merge({}, {}))
    assert wf_to.s["state"] == "needs_attention"

    # finish_merge flips manual_merge_requested right during live_merge_check (line 149-150)
    wf_flip = live_workflow.LiveWorkflow()
    wf_flip.s = {**wf.s}

    async def flip_exec(name, val, **kw):
        if name == "live_merge_check":
            wf_flip.manual_merge_requested = True
        return {"status": "pending"}

    FakeWF.execute_activity = staticmethod(flip_exec)
    asyncio.run(wf_flip.finish_merge({}, {}))
    assert wf_flip.s["state"] == "pr_opened"

    # operation() budget exhausted, cancel before/during/after execute_activity, usage append
    wf_op = live_workflow.LiveWorkflow()
    wf_op.s = {**wf.s, "spent": 7, "reserved": 0, "budget": 7}
    with pytest.raises(ValueError, match="exhausted"):
        asyncio.run(wf_op.operation("live_implement", {}, model_calls=1))
    wf_op.cancel_requested = True
    with pytest.raises(InterruptedError):
        asyncio.run(wf_op.operation("live_implement", {}))
    wf_op.cancel_requested = False

    async def cancel_mid(name, val, **kw):
        wf_op.cancel_requested = True
        return {"usage": {"role": "r"}}

    FakeWF.execute_activity = staticmethod(cancel_mid)
    wf_op.s["spent"] = 0
    with pytest.raises(InterruptedError):
        asyncio.run(wf_op.operation("live_implement", {}, model_calls=1))

    # checked_candidate() failing after 3 repairs, live_test_repair branch, repaired error
    wf_cc = live_workflow.LiveWorkflow()
    wf_cc.s = {**wf.s, "cycle": 3}
    monkeypatch.setattr(live_workflow, "verify_evidence", lambda ev, c: True)
    with pytest.raises(live_workflow.StopRun):
        FakeWF.execute_activity = staticmethod(
            lambda *a, **k: asyncio.sleep(0, result={"files": {"a.py": "x"}, "issues": [{"code": "E1"}]})
        )
        asyncio.run(wf_cc.checked_candidate({}, {"a.py": "x"}, []))

    wf_cc.s["cycle"] = 0

    async def fail_then_err(name, val, **kw):
        if name == "live_preflight":
            return {"files": {"tests/t.py": "x"}, "issues": [{"path": "tests/t.py", "code": "F821"}]}
        return {"error": "repair failed"}

    FakeWF.execute_activity = staticmethod(fail_then_err)
    with pytest.raises(live_workflow.StopRun):
        asyncio.run(wf_cc.checked_candidate({}, {"tests/t.py": "x"}, ["tests/t.py"]))

    # Repair succeeds cleanly -> lines 313-314
    wf_cc_ok = live_workflow.LiveWorkflow()
    wf_cc_ok.s = {**wf.s, "cycle": 0}
    rep_seq = {"pref": 0}

    async def repair_succeeds(name, val, **kw):
        if name == "live_preflight":
            rep_seq["pref"] += 1
            return {
                "files": val["files"],
                "issues": [{"path": "a.py", "code": "E1"}] if rep_seq["pref"] == 1 else [],
            }
        if name == "live_tests":
            return {"evidence": wf.s["evidence"]}
        if name == "live_repair":
            return {"files": {"a.py": "fixed"}, "usage": {"role": "implementer"}}
        return {}

    FakeWF.execute_activity = staticmethod(repair_succeeds)
    assert asyncio.run(wf_cc_ok.checked_candidate({}, {"a.py": "x"}, [])) == {"a.py": "fixed"}

    # Run() full variations: recovery/external_ticket/merge_policy/task_contract + discussion_enabled=False + automatic merge + non-patched reviews + error branches
    good_ev = [
        {
            "kind": k,
            "candidate": "c" * 40,
            "status": "passed",
            **({"tests": 1} if k.endswith("tests") else {}),
        }
        for k in ("code_review", "security_review", "unit_tests", "regression_tests", "lint")
    ]

    def _run_case(
        *,
        patched_flag=True,
        discussion=False,
        prepared=None,
        implemented=None,
        tested=None,
        tests_res=None,
        review_mode="ok",
        merge_mode="automatic",
        cancel_before_pub=False,
        raise_kind=None,
        timeout_wait=False,
    ):
        FakeWF.patched = staticmethod(lambda _n: patched_flag)
        wf_c = live_workflow.LiveWorkflow()

        async def wait_cb(cond, timeout=None):
            if timeout_wait and timeout is not None:
                raise TimeoutError
            if raise_kind == "cancel_wait":
                wf_c.cancel_requested = True
            else:
                wf_c.s["approved_plan"] = wf_c.s["plan_digest"]

        FakeWF.wait_condition = staticmethod(wait_cb)

        async def exec_cb(name, val, **kw):
            if name == "persist":
                return {}
            if raise_kind == "activity_err" and name == "live_implement":
                raise ActivityError(
                    "boom",
                    scheduled_event_id=1,
                    started_event_id=2,
                    identity="id",
                    activity_type=name,
                    activity_id="1",
                    retry_state=None,
                ) from ValueError("gh err")
            if raise_kind == "value_err" and name == "live_implement":
                raise ValueError("budget")
            if name == "live_prepare":
                return prepared or {
                    "usage": {"role": "planner"},
                    "context": {
                        "requirement": "R",
                        "base": {"sha": "b" * 40},
                        "baseline": [],
                        "issue": None,
                        "profile": {"id": "p1", "repository": "o/r"},
                        "model_config": {},
                        "recovery": {"parent_id": "p0", "branch": "codex/b", "head": "h" * 40},
                        "external_ticket": {"backlog_item_id": "b1", "approved_revision": 1},
                        "merge_policy": {"mode": merge_mode},
                        "task_contract": "standard",
                        "plan": {
                            "steps": ["s1"],
                            "decisions": ["d1"],
                            "risks": ["r1"],
                            "acceptance_tests": ["at1"],
                            "questions": ["Q1"] if raise_kind == "questions" else [],
                        },
                    },
                }
            if name == "live_implement":
                return implemented or {"files": {"a.py": "x"}, "usage": {"role": "implementer"}}
            if name == "live_preflight":
                return {"files": val["files"], "issues": []}
            if name == "live_test_author":
                return tested or {
                    "files": {"a.py": "x", "tests/test_a.py": "def test_a(): pass"},
                    "usage": {"role": "test_author"},
                }
            if name == "live_seal":
                return {"candidate": "c" * 40}
            if name == "live_tests":
                if val.get("candidate") == "unsealed-preflight":
                    return {"evidence": good_ev}
                return tests_res or {"evidence": good_ev}
            if name == "live_repair":
                return {"files": val["files"], "usage": {"role": "implementer"}}
            if name == "live_review":
                if review_mode == "exc" and val["kind"] == "code_review":
                    raise ActivityError(
                        "rev err",
                        scheduled_event_id=1,
                        started_event_id=2,
                        identity="id",
                        activity_type=name,
                        activity_id="2",
                        retry_state=None,
                    )
                if cancel_before_pub:
                    wf_c.cancel_requested = True
                return {"evidence": {"kind": val["kind"], "status": "passed", "candidate": "c" * 40}}
            if name == "live_publish":
                return {"number": 99, "url": "https://gh/99"}
            if name == "live_merge_check":
                return {"status": "eligible"}
            if name == "live_merge_execute":
                return {"status": "merged"}
            return {}

        FakeWF.execute_activity = staticmethod(exec_cb)
        return asyncio.run(
            wf_c.run(
                {"title": "T", "requirement": "R", "criteria": ["C1"], "_discussion_enabled": discussion}
            )
        )

    monkeypatch.setattr(live_workflow, "is_test", lambda p, a, ws="": p.startswith("tests/"))
    # Full automatic merge + recovery + external_ticket + unpatched branch
    s1 = _run_case(patched_flag=False, discussion=False, merge_mode="automatic")
    assert s1["state"] == "pr_opened"
    s2 = _run_case(patched_flag=True, discussion=False, merge_mode="automatic")
    assert s2["state"] == "merged"
    prep_err_ctx = {
        "requirement": "R",
        "base": {"sha": "b" * 40},
        "baseline": [],
        "profile": {"id": "p1", "repository": "o/r"},
        "model_config": {},
        "external_ticket": {"backlog_item_id": "b1", "approved_revision": 1},
        "task_contract": "node-feature-v1",
    }
    assert _run_case(prepared={"context": prep_err_ctx, "error": "prep fail"})["state"] == "needs_attention"
    assert _run_case(patched_flag=False, raise_kind="questions")["state"] == "needs_attention"
    assert _run_case(patched_flag=False, timeout_wait=True)["state"] == "expired"
    assert _run_case(patched_flag=False, raise_kind="cancel_wait")["state"] == "cancelled"
    assert _run_case(implemented={"error": "impl fail"})["state"] == "needs_attention"
    assert _run_case(tested={"error": "test fail"})["state"] == "needs_attention"
    assert (
        _run_case(tests_res={"evidence": [{"kind": "unit_tests", "status": "failed"}]})["state"]
        == "needs_attention"
    )
    assert _run_case(review_mode="exc")["state"] == "needs_attention"
    monkeypatch.setattr(live_workflow, "verify_evidence", lambda ev, c: False)
    assert _run_case(review_mode="ok")["state"] == "needs_attention"
    monkeypatch.setattr(live_workflow, "verify_evidence", lambda ev, c: True)
    assert _run_case(cancel_before_pub=True)["state"] == "cancelled"

    # Line 474: cancel_requested set after reviews gather (e.g. during verify_evidence)
    wf_cb = live_workflow.LiveWorkflow()
    monkeypatch.setattr(
        live_workflow,
        "verify_evidence",
        lambda ev, c: setattr(wf_cb, "cancel_requested", True) or True,
    )
    FakeWF.patched = staticmethod(lambda _n: False)

    async def cb_wait(cond, timeout=None):
        if timeout is not None:
            wf_cb.s["approved_plan"] = wf_cb.s["plan_digest"]

    FakeWF.wait_condition = staticmethod(cb_wait)

    async def cb_exec(name, val, **kw):
        if name == "live_prepare":
            return {
                "usage": {"role": "planner"},
                "context": {
                    "requirement": "R",
                    "issue": {"number": 1},
                    "base": {"sha": "b" * 40},
                    "baseline": [],
                    "profile": {"id": "p1", "repository": "o/r"},
                    "model_config": {},
                    "plan": {"steps": ["s"], "risks": ["r"], "acceptance_tests": ["at"], "questions": []},
                },
            }
        if name == "live_implement":
            return {"files": {"a.py": "x"}, "usage": {"role": "implementer"}}
        if name == "live_preflight":
            return {"files": val["files"], "issues": []}
        if name == "live_test_author":
            return {
                "files": {"a.py": "x", "tests/test_a.py": "def test_a(): pass"},
                "usage": {"role": "test_author"},
            }
        if name == "live_seal":
            return {"candidate": "c" * 40}
        if name == "live_tests":
            return {"evidence": wf.s["evidence"]}
        if name == "live_review":
            return {"evidence": {"kind": val["kind"], "status": "passed", "candidate": "c" * 40}}
        return {}

    FakeWF.execute_activity = staticmethod(cb_exec)
    assert (
        asyncio.run(wf_cb.run({"title": "T", "requirement": "R", "criteria": ["C1"]}))["state"] == "cancelled"
    )
    monkeypatch.setattr(live_workflow, "verify_evidence", lambda ev, c: True)
    assert _run_case(patched_flag=False, raise_kind="activity_err")["state"] == "needs_attention"
    assert _run_case(patched_flag=False, raise_kind="value_err")["state"] == "needs_attention"


def test_live_workflow_code_review_repair_and_retry_of(monkeypatch):
    from datetime import UTC, datetime

    from sdlc_platform.live import workflow as live_workflow

    class FakeWF:
        @staticmethod
        def info():
            return SimpleNamespace(workflow_id="live-retry-child")

        @staticmethod
        def now():
            return datetime(2026, 12, 9, tzinfo=UTC)

        @staticmethod
        def patched(_name):
            return True

        @staticmethod
        async def wait_condition(_cond, timeout=None):
            return None

        @staticmethod
        async def all_handlers_finished():
            return True

    monkeypatch.setattr(live_workflow, "workflow", FakeWF)
    monkeypatch.setattr(live_workflow, "is_test", lambda p, a, ws="": p.startswith("tests/"))

    def _run_review_case(
        *,
        max_repairs=3,
        spending=None,
        first_code_status="failed",
        first_sec_status="passed",
        second_code_status="passed",
        repair_error=None,
        repair_spend_test_cycles=0,
        retest_fail=False,
        extra_findings=True,
    ):
        wf_c = live_workflow.LiveWorkflow()
        review_round = {"n": 0}
        preflight_calls = {"n": 0}

        async def wait_cb(_cond, timeout=None):
            wf_c.s["approved_plan"] = wf_c.s["plan_digest"]

        FakeWF.wait_condition = staticmethod(wait_cb)

        async def exec_cb(name, val, **kw):
            if name == "persist":
                return {}
            if name == "live_prepare":
                return {
                    "usage": {"role": "planner"},
                    "context": {
                        "requirement": "R",
                        "base": {"sha": "b" * 40},
                        "baseline": [],
                        "issue": None,
                        "profile": {"id": "p1", "repository": "o/r", "max_repairs": max_repairs},
                        "spending": spending,
                        "model_config": {},
                        "plan": {
                            "steps": ["s1"],
                            "decisions": [],
                            "risks": [],
                            "acceptance_tests": ["at1"],
                            "questions": [],
                        },
                    },
                }
            if name == "live_implement":
                return {"files": {"a.py": "x"}, "usage": {"role": "implementer"}}
            if name == "live_preflight":
                preflight_calls["n"] += 1
                if (
                    repair_spend_test_cycles
                    and preflight_calls["n"] > 2
                    and preflight_calls["n"] <= 2 + repair_spend_test_cycles
                ):
                    return {"files": val["files"], "issues": [{"kind": "lint", "status": "failed"}]}
                return {"files": val["files"], "issues": []}
            if name == "live_test_author":
                return {
                    "files": {"a.py": "x", "tests/test_a.py": "def test_a(): pass"},
                    "usage": {"role": "test_author"},
                }
            if name == "live_repair":
                if repair_error:
                    return {"error": repair_error, "usage": {}}
                return {"files": {**val["files"], "a.py": "x2"}, "usage": {"role": "implementer"}}
            if name == "live_seal":
                cand = "c" * 40 if review_round["n"] == 0 else "d" * 40
                return {"candidate": cand}
            if name == "live_tests":
                if val.get("candidate") == "unsealed-preflight":
                    return {
                        "evidence": [{"kind": "unit_tests", "candidate": "u", "status": "passed", "tests": 1}]
                    }
                st = "failed" if (retest_fail and val["candidate"] == "d" * 40) else "passed"
                return {
                    "evidence": [
                        {
                            "kind": k,
                            "candidate": val["candidate"],
                            "status": st,
                            **({"tests": 1} if k.endswith("tests") else {}),
                        }
                        for k in ("unit_tests", "regression_tests", "lint")
                    ]
                }
            if name == "live_review":
                if val["kind"] == "code_review":
                    review_round["n"] += 1
                    st = first_code_status if review_round["n"] == 1 else second_code_status
                    findings = ["Missing OpenAPI example"] if st == "failed" and extra_findings else []
                    return {
                        "evidence": {
                            "kind": "code_review",
                            "candidate": val["candidate"],
                            "status": st,
                            "findings": findings,
                            "tests": None,
                        }
                    }
                return {
                    "evidence": {
                        "kind": "security_review",
                        "candidate": val["candidate"],
                        "status": first_sec_status,
                        "findings": [],
                        "tests": None,
                    }
                }
            if name == "live_publish":
                return {"number": 88, "url": "https://gh/88"}
            return {}

        FakeWF.execute_activity = staticmethod(exec_cb)
        monkeypatch.setattr(
            live_workflow,
            "verify_evidence",
            lambda ev, cand: all(e.get("status") == "passed" and e.get("candidate") == cand for e in ev),
        )
        return asyncio.run(
            wf_c.run({"title": "T", "requirement": "R", "criteria": ["C1"], "_retry_of": "parent-1"})
        )

    # Happy path: 1 code_review repair cycle recovers and opens PR, preserving _retry_of
    s_ok = _run_review_case()
    assert s_ok["state"] == "pr_opened"
    assert s_ok["recovery_of"] == "parent-1"
    assert s_ok["spent"] == 8 and s_ok["budget"] == 10

    limited = _run_review_case(max_repairs=0)
    assert limited["state"] == "needs_attention" and limited["spent"] == 5
    capped = _run_review_case(spending={"execution_calls": 5, "discussion_calls": 0})
    assert capped["budget"] == 5 and capped["spent"] == 5 and capped["discussion_budget"] == 0
    assert _run_review_case(max_repairs=1, repair_spend_test_cycles=1)["spent"] == 6

    # live_repair returns error -> stops cleanly
    s_err = _run_review_case(repair_error="Repair invalid")
    assert s_err["state"] == "needs_attention"

    # Security finding still stops without attempting review repair
    s_sec = _run_review_case(first_code_status="passed", first_sec_status="failed", extra_findings=False)
    assert s_sec["state"] == "needs_attention"

    # Budget insufficient after test repairs during review-repair -> stops cleanly before seal/review
    s_budget = _run_review_case(repair_spend_test_cycles=3, max_repairs=4)
    assert s_budget["state"] == "needs_attention"
    assert s_budget["stop_code"] == "verification_budget" and s_budget["spent"] == 8
    # Existing Temporal histories must retain the previous stop point.
    with monkeypatch.context() as legacy:
        legacy.setattr(
            FakeWF,
            "patched",
            staticmethod(lambda key: key not in {"reserve-verification-v1", "project-repair-limit-v1"}),
        )
        old = _run_review_case(repair_spend_test_cycles=3)
        assert old["spent"] == 9 and old["state"] == "needs_attention"

    # Retest failure after code-review repair stops cleanly
    s_retest = _run_review_case(retest_fail=True)
    assert s_retest["state"] == "needs_attention"

    # Second code review still fails -> stops cleanly
    s_fail2 = _run_review_case(second_code_status="failed")
    assert s_fail2["state"] == "needs_attention"

    # Early live_prepare ActivityError still retains backlog_item_id, approved_revision, ticket, and recovery_of
    async def fail_prepare(name, val, **kw):
        if name == "live_prepare":
            raise ActivityError(
                "HTTP 503",
                scheduled_event_id=1,
                started_event_id=2,
                identity="id",
                activity_type=name,
                activity_id="1",
                retry_state=None,
            )
        return {}

    FakeWF.execute_activity = staticmethod(fail_prepare)
    wf_early = live_workflow.LiveWorkflow()
    s_early = asyncio.run(
        wf_early.run(
            {
                "title": "T",
                "requirement": "R",
                "criteria": ["C1"],
                "_retry_of": "parent-early",
                "_external_ticket": {
                    "repository": "o/r",
                    "backlog_item_id": "bl-early",
                    "approved_revision": 3,
                },
            }
        )
    )
    assert s_early["state"] == "needs_attention"
    assert s_early["recovery_of"] == "parent-early"
    assert s_early["backlog_item_id"] == "bl-early"
    assert s_early["approved_revision"] == 3
    assert s_early["ticket"]["backlog_item_id"] == "bl-early"

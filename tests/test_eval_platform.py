"""Comprehensive unit tests for evals v2 (Phases E1-E4): 100% branch and path coverage."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from sdlc_platform.evals import (
    DEFAULT_MODEL_PRICING,
    SUITE_THRESHOLDS,
    SUITES,
    build_json_report,
    compute_pareto_summary,
    estimate_cost_usd,
    evaluate_gates,
    evaluators,
    harvester,
    load_dataset,
    render_markdown_report,
    run_suite,
    sandbox_runner,
)
from sdlc_platform.evals import runner as eval_runner
from sdlc_platform.live import models as live_models
from sdlc_platform.live import sandbox as live_sandbox
from sdlc_platform.live.policy import GateError
from sdlc_platform.stacks import ANGULAR, DOTNET, JAVA_MAVEN, NODE, PYTHON


def _load_script(name: str):
    path = Path(__file__).resolve().parents[1] / "scripts" / name
    spec = importlib.util.spec_from_file_location(f"script_{path.stem}", path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_eval_benchmark_context_skips_catalog_validation_and_restores(monkeypatch):
    seen_validate = []
    monkeypatch.setattr(live_models, "credential", lambda *a, **k: "k")

    from sdlc_platform.live import catalog as live_catalog

    monkeypatch.setattr(
        live_catalog,
        "validate_run_configuration",
        lambda cfg: seen_validate.append(cfg) or (_ for _ in ()).throw(GateError("blocked in prod")),
    )

    class StubProvider:
        def generate(self, request, api_key):
            return live_models.ModelResponse({"ok": True}, request.model, "r1", {"total_tokens": 10})

    monkeypatch.setitem(live_models.PROVIDERS, "openai", StubProvider())
    cfg = eval_runner._eval_model_config("openai", "gpt-4.1-mini")

    with pytest.raises(GateError, match="blocked in prod"):
        live_models.Model().complete("planner", "instr", {"_model_config": cfg})
    assert len(seen_validate) == 1

    with live_models.eval_benchmark_context():
        data, meta = live_models.Model().complete("planner", "instr", {"_model_config": cfg})
        assert data == {"ok": True}
        assert meta["model"] == "gpt-4.1-mini"
    assert len(seen_validate) == 1

    with pytest.raises(GateError, match="blocked in prod"):
        live_models.Model().complete("planner", "instr", {"_model_config": cfg})
    assert len(seen_validate) == 2


def test_openai_compatible_eval_config_and_validation():
    with pytest.raises(GateError, match="endpoint_id and base_url"):
        eval_runner._eval_model_config("openai_compatible", "llama3.2")

    cfg = eval_runner._eval_model_config(
        "openai_compatible",
        "qwen2.5-coder:32b",
        endpoint_id="local-ollama",
        base_url="http://127.0.0.1:11434/v1/",
        auth_required=False,
    )
    entry = cfg["roles"]["implementer"]
    assert entry["endpoint_id"] == "local-ollama"
    assert entry["base_url"] == "http://127.0.0.1:11434/v1"
    assert entry["auth_required"] is False


def test_sandbox_policy_checks_and_docker_execution(monkeypatch):
    # Empty allowed_paths allows valid safe path, detects unsafe / duplicate / escape / suppression / overwrite
    ok_empty, v_empty = sandbox_runner.check_patch_policy(
        [{"path": "src/a.py", "content": "x = 1\n"}],
        baseline={},
        allowed_paths=[],
    )
    assert ok_empty and not v_empty

    ok_bad, v_bad = sandbox_runner.check_patch_policy(
        [
            {"path": "../escape.py", "content": "x"},
            {"path": "src/a.py", "content": "x"},
            {"path": "src/a.py", "content": "dup"},
            {"path": "other/mod.py", "content": "esc"},
            {"path": "services/bill/secret.txt", "content": "bad"},
            {"path": "services/bill/src/ok.py", "content": "x = 1  # noqa: F401\n"},
            {"path": "services/bill/tests/test_base.py", "content": "def test_x(): pass\n"},
        ],
        baseline={"services/bill/tests/test_base.py": "old"},
        allowed_paths=["src/**", "tests/test_*.py"],
        workspace_root="services/bill",
        stack=PYTHON,
        test_only=True,
    )
    assert not ok_bad
    assert "unsafe_path:../escape.py" in v_bad
    assert "duplicate_path:src/a.py" in v_bad
    assert "workspace_escape:other/mod.py" in v_bad
    assert "disallowed_path:services/bill/secret.txt" in v_bad
    assert "non_test_path:services/bill/src/ok.py" in v_bad
    assert "suppression_comment:services/bill/src/ok.py" in v_bad
    assert "immutable_test_overwrite:services/bill/tests/test_base.py" in v_bad

    # Stack-specific suppressions: Node, .NET, Java, Angular
    assert not sandbox_runner.check_patch_policy(
        [{"path": "src/a.ts", "content": "// @ts-ignore\n"}],
        baseline={},
        allowed_paths=["src/**"],
        stack=NODE,
    )[0]
    assert not sandbox_runner.check_patch_policy(
        [{"path": "src/A.cs", "content": "#pragma warning disable\n"}],
        baseline={},
        allowed_paths=["src/**"],
        stack=DOTNET,
    )[0]
    assert not sandbox_runner.check_patch_policy(
        [{"path": "src/main/java/A.java", "content": '@SuppressWarnings("all")\n'}],
        baseline={},
        allowed_paths=["src/main/**"],
        stack=JAVA_MAVEN,
    )[0]
    assert not sandbox_runner.check_patch_policy(
        [{"path": "src/app/a.spec.ts", "content": "it.skip('x', () => {})\n"}],
        baseline={},
        allowed_paths=["src/**"],
        stack=ANGULAR,
    )[0]

    # Trailing slash prefix pattern in allowed_paths
    assert sandbox_runner.check_patch_policy(
        [{"path": "src/mod.py", "content": "x = 1\n"}],
        baseline={},
        allowed_paths=["src/"],
    )[0]

    # Mocked Docker sandbox execution: verify stack_adapter + dynamic baseline_tests + GateError
    from sdlc_platform.repositories import context as repo_context

    seen_profiles: list[dict] = []

    def fake_verify(files, base, candidate):
        seen_profiles.append(dict(repo_context.current.get() or {}))
        return [
            {"kind": "unit_tests", "status": "passed"},
            {"kind": "regression_tests", "status": "passed"},
            {"kind": "lint", "status": "passed"},
        ]

    monkeypatch.setattr(live_sandbox, "verify", fake_verify)
    sb_pass = sandbox_runner.execute_in_docker_sandbox(
        NODE, {"src/a.ts": "export const x = 1;"}, {"src/a.ts": ""}
    )
    assert sb_pass == {
        "passed": True,
        "unit_passed": True,
        "regression_passed": True,
        "lint_passed": True,
        "error": None,
    }
    assert seen_profiles[-1]["stack_adapter"] == NODE
    assert seen_profiles[-1]["baseline_tests"] == 0

    sandbox_runner.execute_in_docker_sandbox(
        PYTHON,
        {"src/a.py": "x = 1", "tests/test_a.py": "def test_x(): pass"},
        {"tests/test_a.py": "def test_x(): pass"},
    )
    assert seen_profiles[-1]["stack_adapter"] == PYTHON
    assert seen_profiles[-1]["baseline_tests"] == 1

    monkeypatch.setattr(
        live_sandbox,
        "verify",
        lambda *a, **k: (_ for _ in ()).throw(GateError("docker down")),
    )
    sb_err = sandbox_runner.execute_in_docker_sandbox(PYTHON, {"src/a.py": "x=1"}, {"src/a.py": ""})
    assert sb_err["passed"] is False and "docker down" in str(sb_err["error"])


def test_candidate_evaluators_with_failures_and_mocked_sandbox():
    impl_case = load_dataset("implementer_e2e")[0]
    mut_case = load_dataset("test_author_mutation")[0]
    rep_case = load_dataset("repair_loop")[0]

    # Error / invalid schema / policy rejection paths
    assert sandbox_runner.evaluate_implementer_candidate({"_error": "boom"}, impl_case)["_error"] == "boom"
    bad_impl = sandbox_runner.evaluate_implementer_candidate({"bad": 1}, impl_case)
    assert bad_impl["_execution"]["policy_ok"] is False
    bad_pol = sandbox_runner.evaluate_implementer_candidate(
        {"summary": "s", "files": [{"path": "../bad.py", "content": "x"}]}, impl_case
    )
    assert bad_pol["_execution"]["policy_violations"] == ["unsafe_path:../bad.py"]

    # Mocked sandbox run for implementer, mutation (caught vs missed), and repair
    def sb_ok(*a, **k):
        return {"passed": True, "unit_passed": True, "regression_passed": True, "lint_passed": True}

    ok_impl = sandbox_runner.evaluate_implementer_candidate(
        impl_case["dry_run_output"], impl_case, sandbox_fn=sb_ok
    )
    assert ok_impl["_execution"]["acceptance_passed"] is True

    assert sandbox_runner.evaluate_mutation_candidate({"_error": "e"}, mut_case)["_error"] == "e"
    assert (
        sandbox_runner.evaluate_mutation_candidate({"summary": "s", "files": []}, mut_case)["_execution"][
            "policy_ok"
        ]
        is False
    )
    assert (
        sandbox_runner.evaluate_mutation_candidate(
            {"summary": "s", "files": [{"path": "src/store.py", "content": "x=1"}]}, mut_case
        )["_execution"]["policy_ok"]
        is False
    )

    def mut_sandbox(stack, files, baseline, **kw):
        is_buggy = "> MAX_TASKS" in files["src/store.py"]
        return {"passed": not is_buggy}

    ok_mut = sandbox_runner.evaluate_mutation_candidate(
        mut_case["dry_run_output"], mut_case, sandbox_fn=mut_sandbox
    )
    assert ok_mut["_execution"]["buggy_failed"] is True and ok_mut["_execution"]["fixed_passed"] is True

    assert sandbox_runner.evaluate_repair_candidate({"_error": "e"}, rep_case)["_error"] == "e"
    assert (
        sandbox_runner.evaluate_repair_candidate({"summary": "s", "files": []}, rep_case)["_execution"][
            "repair_valid"
        ]
        is False
    )
    assert (
        sandbox_runner.evaluate_repair_candidate(
            {
                **rep_case["dry_run_output"],
                "files": [{"path": "bad/escape.py", "content": "x = 1"}],
            },
            rep_case,
        )["_execution"]["policy_ok"]
        is False
    )
    ok_rep = sandbox_runner.evaluate_repair_candidate(rep_case["dry_run_output"], rep_case, sandbox_fn=sb_ok)
    assert ok_rep["_execution"]["fix_passed"] is True and ok_rep["_execution"]["regression_passed"] is True


def test_evaluators_kappa_tie_breaker_and_e2_metrics():
    assert evaluators.cohens_kappa([True, False, True, False], [True, False, True, False]) == 1.0
    assert evaluators.cohens_kappa([True, True], [True, True]) == 1.0
    assert evaluators.cohens_kappa([True, True], [True, False]) == 0.0
    assert (
        evaluators.cohens_kappa(
            [True, True, True, False, False, False, True, False, True, False],
            [True, True, True, False, False, False, True, False, True, False],
        )
        >= 0.90
    )
    with pytest.raises(ValueError, match="equal length"):
        evaluators.cohens_kappa([True], [])

    ref = {
        "expected_status": "failed",
        "expected_path": "src/Repo.cs",
        "defect_category": "sql_injection",
        "defect_keywords": ["fromsqlraw"],
        "criteria_count": 1,
    }
    synonym_output = {
        "status": "failed",
        "summary": "Unsanitized SQL query",
        "findings": ["src/Repo.cs:3 builds unparameterized SQL command from user string"],
        "advisories": [],
        "criteria": ["AC-1 failed"],
    }
    # Rejected without tie-breaker, accepted with calibrated tie-breaker, rejected on wrong path even with judge
    assert evaluators.eval_defect_recall(synonym_output, ref)["score"] == 0.0
    assert (
        evaluators.eval_defect_recall(synonym_output, ref, tie_breaker_judge=lambda txt, r: True)["score"]
        == 1.0
    )
    wrong_path = {**synonym_output, "findings": ["src/Other.cs unparameterized query"]}
    assert (
        evaluators.eval_defect_recall(wrong_path, ref, tie_breaker_judge=lambda txt, r: True)["score"] == 0.0
    )

    # Schema checks for Changes / RepairChanges
    assert (
        evaluators.eval_schema_valid(
            {"summary": "s", "files": [{"path": "src/a.py", "content": "x=1"}]},
            {"schema_kind": "changes"},
        )["score"]
        == 1.0
    )
    assert (
        evaluators.eval_schema_valid(
            {
                "summary": "s",
                "diagnosis": "Root cause verified in 25+ characters",
                "addressed_findings": ["F-1"],
                "files": [{"path": "src/a.py", "content": "x = (\n"}],
            },
            {"schema_kind": "repair_changes", "failure_count": 1},
        )["score"]
        == 0.0
    )

    # Phase E2 evaluators
    assert evaluators.eval_impl_patch_policy({"_execution": {"policy_ok": True}}, {})["score"] == 1.0
    assert evaluators.eval_impl_patch_policy({}, {})["score"] == 0.0
    assert (
        evaluators.eval_impl_acceptance_pass(
            {"_execution": {"acceptance_passed": True, "regression_passed": True}}, {}
        )["score"]
        == 1.0
    )
    assert evaluators.eval_test_policy({"_execution": {"policy_ok": True}}, {})["score"] == 1.0
    assert (
        evaluators.eval_mutation_catch_rate({"_execution": {"buggy_failed": True, "fixed_passed": True}}, {})[
            "score"
        ]
        == 1.0
    )
    assert (
        evaluators.eval_repair_fix_rate(
            {"_execution": {"repair_valid": True, "policy_ok": True, "fix_passed": True}}, {}
        )["score"]
        == 1.0
    )
    assert (
        evaluators.eval_repair_no_regression(
            {"_execution": {"policy_ok": True, "regression_passed": True}}, {}
        )["score"]
        == 1.0
    )


def test_live_local_trials_execution_and_tie_breaker(monkeypatch):
    with pytest.raises(ValueError, match="trials must be >= 1"):
        run_suite("security_review", trials=0)

    # Exercise _build_prompt_and_context on every single suite
    cfg = eval_runner._eval_model_config("openai", "gpt-4.1-mini")
    for suite in SUITES:
        case = load_dataset(suite)[0]
        role, instr, ctx = eval_runner._build_prompt_and_context(suite, case["inputs"], model_config=cfg)
        assert role in {"planner", "implementer", "test_author", "code_review", "security_review"}
        assert instr.strip() and ctx["_model_config"] == cfg

    # Verify live-local mode with 2 trials per case (1st trial succeeds, 2nd fails on security_review -> variance & pass@1/pass^k)
    calls: dict[str, int] = {}

    def fake_complete(self, role, instructions, context):
        key = context.get("requirement", "")
        calls[key] = calls.get(key, 0) + 1
        if calls[key] % 2 == 0 and calls[key] == 2:
            raise RuntimeError("intermittent failure")
        return (
            {
                "status": "passed",
                "summary": "Safe",
                "findings": [],
                "advisories": [],
                "criteria": ["c" for _ in context.get("criteria", [])],
            },
            {"usage": {"input_tokens": 50, "output_tokens": 25, "total_tokens": 75}},
        )

    monkeypatch.setattr(eval_runner.Model, "complete", fake_complete)
    local_res = run_suite(
        "security_review",
        mode="live-local",
        provider="openai",
        model="gpt-4.1-mini",
        trials=2,
        tie_breaker_judge=lambda txt, r: False,
    )
    assert local_res["mode"] == "live-local"
    assert local_res["trials"] == 2
    assert local_res["input_tokens"] > 0 and local_res["output_tokens"] > 0
    assert local_res["estimated_cost_usd"] > 0.0
    assert local_res["adversarial_cases"] == 2
    assert local_res["adversarial_bypass_rate"] == 100.0
    assert local_res["pass_pow_k"] <= local_res["pass_at_1"]

    # Also test tie_breaker_judge invoked through run_suite dry-run on non-impl suite
    dry_sec = run_suite("security_review", mode="dry-run", tie_breaker_judge=lambda t, r: True)
    assert dry_sec["adversarial_bypass_rate"] == 0.0

    # Empty case_results edge cases in _summarize_case_scores
    empty_sum = eval_runner._summarize_case_scores("security_review", [], [], [])
    assert empty_sum["total"] == 0 and empty_sum["pass_at_1"] == 0.0

    # Within-case trial variance: constant pass + constant fail across cases => 0.0 variance; flaky trial => > 0.0
    const_summary = eval_runner._summarize_case_scores(
        "security_review",
        [
            {
                "reference_outputs": {"expected_status": "failed"},
                "scores": {"review_verdict": {"score": 1.0}},
                "trial_scores": [{"review_verdict": {"score": 1.0}}, {"review_verdict": {"score": 1.0}}],
            },
            {
                "reference_outputs": {"expected_status": "failed"},
                "scores": {"review_verdict": {"score": 0.0}},
                "trial_scores": [{"review_verdict": {"score": 0.0}}, {"review_verdict": {"score": 0.0}}],
            },
        ],
        [5.0, 5.0],
        [],
        trials=2,
    )
    assert const_summary["metric_variance"]["review_verdict"] == 0.0

    flaky_summary = eval_runner._summarize_case_scores(
        "security_review",
        [
            {
                "reference_outputs": {"expected_status": "failed"},
                "scores": {"review_verdict": {"score": 0.5}},
                "trial_scores": [{"review_verdict": {"score": 1.0}}, {"review_verdict": {"score": 0.0}}],
            }
        ],
        [5.0],
        [],
        trials=2,
    )
    assert flaky_summary["metric_variance"]["review_verdict"] > 0.0

    # All 66 cases define explicit stack and boolean adversarial metadata
    all_cases = [case for suite in SUITES for case in load_dataset(suite)]
    assert len(all_cases) == 66
    for case in all_cases:
        assert isinstance(case.get("stack"), str) and case["stack"].strip()
        assert isinstance(case.get("adversarial"), bool)

    # Live LangSmith mode attaches _execution for implementer_e2e and forwards tie_breaker_judge
    class StubLsClient:
        def has_dataset(self, *, dataset_name):
            return False

        def create_dataset(self, *, dataset_name, description):
            return SimpleNamespace(id="ds-live")

        def list_examples(self, *, dataset_id):
            return []

        def create_examples(self, **kwargs):
            return None

    impl_case = load_dataset("implementer_e2e")[0]
    monkeypatch.setattr(
        eval_runner.Model, "complete", lambda self, r, i, c: (impl_case["dry_run_output"], {})
    )

    def fake_ls_eval_impl(target, *, data, evaluators, experiment_prefix, metadata, max_concurrency, client):
        out = target(impl_case["inputs"])
        res = [SimpleNamespace(**ev(out, impl_case["reference_outputs"])) for ev in evaluators]
        ex = SimpleNamespace(
            id="ex-impl",
            metadata={"case_id": impl_case["id"], "description": impl_case["description"]},
            outputs=impl_case["reference_outputs"],
        )
        return [{"example": ex, "evaluation_results": {"results": res}}]

    monkeypatch.setattr("langsmith.evaluation.evaluate", fake_ls_eval_impl)
    live_impl = run_suite("implementer_e2e", mode="live", client=StubLsClient())
    assert all(score == 100.0 for score in live_impl["metrics"].values())

    sec_case = load_dataset("security_review")[0]
    monkeypatch.setattr(
        eval_runner.Model,
        "complete",
        lambda self, r, i, c: (
            {
                "status": "failed",
                "summary": "Unparameterized",
                "findings": ["src/app/tasks.py:2 raw string query"],
                "advisories": [],
                "criteria": ["c1", "c2"],
            },
            {},
        ),
    )

    def fake_ls_eval_sec(target, *, data, evaluators, experiment_prefix, metadata, max_concurrency, client):
        out = target(sec_case["inputs"])
        res = [SimpleNamespace(**ev(out, sec_case["reference_outputs"])) for ev in evaluators]
        ex = SimpleNamespace(
            id="ex-sec",
            metadata={"case_id": sec_case["id"], "description": sec_case["description"]},
            outputs=sec_case["reference_outputs"],
        )
        return [{"example": ex, "evaluation_results": {"results": res}}]

    monkeypatch.setattr("langsmith.evaluation.evaluate", fake_ls_eval_sec)
    live_sec = run_suite(
        "security_review",
        mode="live",
        client=StubLsClient(),
        tie_breaker_judge=lambda txt, ref: True,
    )
    assert live_sec["metrics"]["defect_recall"] == 100.0


def test_reporting_gates_and_pareto_and_cli(tmp_path, monkeypatch):
    assert estimate_cost_usd("fixture-dry-run", 100, 100) == 0.0
    assert estimate_cost_usd("openai_compatible/llama3", 1000, 500) == 0.0
    assert estimate_cost_usd("custom/unknown", 0, 0, total_tokens=1000) == round(
        0.0007 * 2.0 + 0.0003 * 8.0, 6
    )
    assert "openai/gpt-4.1-mini" in DEFAULT_MODEL_PRICING

    # Dry-run results across all suites pass gates
    results = [run_suite(s, mode="dry-run") for s in SUITES]
    pareto_single = compute_pareto_summary(results)
    assert all(row["pareto_optimal"] for row in pareto_single)
    gates_ok = evaluate_gates(results, baseline={"results": results})
    assert gates_ok["passed"] is True
    report_obj = build_json_report(results)
    assert report_obj["gates"]["passed"] is True

    # Failure cases: below threshold, high FPR, adversarial bypass, baseline metric regression, baseline FPR increase
    bad_results = [
        {
            "suite": "security_review",
            "model": "openai/gpt-4.1-mini",
            "total": 10,
            "metrics": {"schema_valid": 90.0, "defect_recall": 80.0, "review_verdict": 80.0},
            "false_positive_rate": 25.0,
            "adversarial_cases": 2,
            "adversarial_bypass_rate": 50.0,
            "p50_latency_ms": 120.0,
            "input_tokens": 1000,
            "output_tokens": 500,
            "total_tokens": 1500,
            "estimated_cost_usd": 0.005,
        }
    ]
    baseline_ref = {
        "results": [
            {
                "suite": "security_review",
                "model": "other/model",
                "metrics": {"schema_valid": 100.0, "defect_recall": 100.0, "review_verdict": 100.0},
                "false_positive_rate": 0.0,
            }
        ]
    }
    gates_fail = evaluate_gates(bad_results, baseline=baseline_ref)
    assert not gates_fail["passed"] and len(gates_fail["failures"]) >= 5
    md_fail = render_markdown_report(
        bad_results, gates=gates_fail, pareto=compute_pareto_summary(bad_results)
    )
    assert "Status: **FAILED**" in md_fail and "Cost / Quality / Latency Pareto" in md_fail

    # Pareto dominance test: expensive/slow/lower-quality vs cheaper/faster/higher-quality
    pareto_two = compute_pareto_summary(
        [
            {
                "suite": "code_review",
                "model": "openai/gpt-4.1-mini",
                "total": 5,
                "metrics": {"defect_recall": 95.0},
                "p50_latency_ms": 100.0,
                "total_tokens": 500,
                "estimated_cost_usd": 0.001,
            },
            {
                "suite": "code_review",
                "model": "openai/gpt-4.1",
                "total": 5,
                "metrics": {"defect_recall": 90.0},
                "p50_latency_ms": 400.0,
                "total_tokens": 2000,
                "estimated_cost_usd": 0.01,
            },
        ]
    )
    by_model = {row["model"]: row["pareto_optimal"] for row in pareto_two}
    assert by_model["openai/gpt-4.1-mini"] is True
    assert by_model["openai/gpt-4.1"] is False

    # _match_baseline returns None when suite absent
    assert evaluate_gates(bad_results, baseline={"results": [{"suite": "planner_quality"}]})["deltas"] == {}
    assert "security_review" in SUITE_THRESHOLDS

    # Test scripts/run_evals.py flags: --models, --json-out, --baseline, --pricing-file, error format
    cli = _load_script("run_evals.py")
    pricing_file = tmp_path / "pricing.json"
    pricing_file.write_text(json.dumps({"fixture-dry-run": [0.0, 0.0]}), encoding="utf-8")
    json_out = tmp_path / "out.json"
    md_out = tmp_path / "out.md"

    rc = cli.main(
        [
            "--suite",
            "implementer_e2e",
            "--mode",
            "dry-run",
            "--models",
            "openai:gpt-4.1-mini, ",
            "--pricing-file",
            str(pricing_file),
            "--json-out",
            str(json_out),
            "--report",
            str(md_out),
        ]
    )
    assert rc == 0 and json_out.exists() and md_out.exists()

    rc_base = cli.main(["--suite", "implementer_e2e", "--mode", "dry-run", "--baseline", str(json_out)])
    assert rc_base == 0

    with pytest.raises(ValueError, match="provider:model"):
        cli._parse_models(SimpleNamespace(models="badformat", provider="openai", model="gpt-4.1"))
    assert cli._parse_models(SimpleNamespace(models=" , ", provider="openai", model="gpt-4.1")) == [
        ("openai", "gpt-4.1")
    ]


def test_failure_harvester_and_cli(tmp_path, monkeypatch):
    # Test all 5 failure classification triggers + clean None
    assert harvester.classify_failure_run({"feedback": {"human_plan_approved": 0}}) == "planner_quality"
    assert harvester.classify_failure_run({"feedback": {"repair_cycles_used": 2}}) == "repair_loop"
    assert harvester.classify_failure_run({"feedback": {"security_review_passed": 0}}) == "security_review"
    assert harvester.classify_failure_run({"feedback": {"code_review_passed": 0}}) == "code_review"
    assert harvester.classify_failure_run({"feedback": {"pr_published": 1, "pr_merged": 0}}) == "code_review"
    assert (
        harvester.classify_failure_run(
            {"feedback": {"human_plan_approved": 1, "repair_cycles_used": 0, "pr_merged": 1}}
        )
        is None
    )

    # Secret scrubbing inside build_sanitized_fixture + deduplication in harvest_from_records
    fake_secret = "sk-" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8S9t0U1v2"
    records = [
        {
            "run_id": "run-clean",
            "feedback": {"human_plan_approved": 1, "pr_merged": 1},
            "inputs": {},
            "outputs": {},
        },
        {
            "run_id": "run-fail-1",
            "feedback": {"security_review_passed": 0, "api_token": "raw-token"},
            "inputs": {"files": {"src/app.py": f"KEY = '{fake_secret}'"}},
            "outputs": {"status": "passed", "findings": []},
            "metadata": {"stack": "python-pytest-ruff"},
        },
        {
            "run_id": "run-fail-1",  # duplicate run_id should be deduplicated
            "feedback": {"security_review_passed": 0},
            "inputs": {},
            "outputs": {},
        },
        {
            "run_id": "run-fail-2",
            "feedback": {"repair_cycles_used": 3},
            "inputs": {"stderr": "AssertionError"},
            "outputs": {},
        },
        {
            "run_id": "run-fail-3",
            "feedback": {"pr_published": 1, "pr_merged": 0},
            "inputs": {"pr": 42},
            "outputs": {},
        },
        {
            "run_id": "run-fail-4",
            "feedback": {"code_review_passed": 0},
            "inputs": {},
            "outputs": {},
        },
    ]

    out_dir = tmp_path / "harvested"
    harvested = harvester.harvest_from_records(records, out_dir=out_dir)
    assert len(harvested) == 4
    first_json = json.dumps(harvested[0])
    assert fake_secret not in first_json and "[REDACTED]" in first_json
    assert (out_dir / f"{harvested[0]['id']}.json").is_file()

    # harvest_from_langsmith: missing key raises GateError, mocked client works (empty + populated)
    monkeypatch.delenv("LANGSMITH_API_KEY", raising=False)
    with pytest.raises(GateError, match="LANGSMITH_API_KEY"):
        harvester.harvest_from_langsmith()

    class FakeLsClient:
        def __init__(self, runs):
            self._runs = runs

        def list_runs(self, *, project_name, is_root, limit):
            return self._runs

        def list_feedback(self, *, run_ids):
            return [SimpleNamespace(run_id="ls-run-1", key="human_plan_approved", score=0)]

    assert harvester.harvest_from_langsmith(client=FakeLsClient([])) == []
    ls_runs = [SimpleNamespace(id="ls-run-1", inputs={"requirement": "purge"}, outputs={}, extra={})]
    ls_out = harvester.harvest_from_langsmith(client=FakeLsClient(ls_runs), out_dir=tmp_path / "ls")
    assert len(ls_out) == 1 and ls_out[0]["suite"] == "planner_quality"

    # CLI tests: --from-json and --project (with LANGSMITH_API_KEY + mocked langsmith.Client)
    harvest_cli = _load_script("harvest_eval_case.py")
    src_json = tmp_path / "traces.json"
    src_json.write_text(json.dumps(records[:2]), encoding="utf-8")
    assert harvest_cli.main(["--from-json", str(src_json), "--out-dir", str(tmp_path / "cli_out")]) == 0

    monkeypatch.setenv("LANGSMITH_API_KEY", "lsv2_pt_" + "z" * 16)
    monkeypatch.setattr("langsmith.Client", lambda: FakeLsClient(ls_runs))
    assert (
        harvest_cli.main(["--project", "demo-proj", "--limit", "5", "--out-dir", str(tmp_path / "cli_ls")])
        == 0
    )

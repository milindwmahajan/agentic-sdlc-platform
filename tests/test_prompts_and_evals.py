import importlib.util
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from sdlc_platform.evals import SUITES, evaluators, load_dataset, render_markdown_report, run_suite
from sdlc_platform.evals import runner as eval_runner
from sdlc_platform.live import prompts
from sdlc_platform.live.policy import GateError


def test_prompt_registry_and_hub_sync(monkeypatch):
    specs = prompts.list_prompts()
    assert len(specs) == 14
    for spec in specs:
        assert spec.instructions.strip()
        digest = spec.digest()
        assert len(digest) == 64
        assert prompts.get_prompt(spec.name) == spec

    with pytest.raises(KeyError, match="Unknown prompt"):
        prompts.get_prompt("nonexistent_prompt")

    fake_client = MagicMock()
    fake_client.push_prompt.return_value = "https://smith.langchain.com/hub/sdlc-studio-code-review"
    pushed = prompts.push_prompts_to_hub(client=fake_client, prefix="demo")
    assert len(pushed) == 14
    assert pushed[0]["identifier"].startswith("demo-")
    assert fake_client.push_prompt.call_count == 14

    monkeypatch.setattr("langsmith.Client", lambda: fake_client)
    fake_client.reset_mock()
    pushed_default = prompts.push_prompts_to_hub()
    assert len(pushed_default) == 14


def test_datasets_load_and_unknown_suite_rejected():
    counts = {}
    for suite in SUITES:
        cases = load_dataset(suite)
        counts[suite] = len(cases)
        ids = [c["id"] for c in cases]
        assert len(ids) == len(set(ids))
        for case in cases:
            assert case["suite"] == suite
            assert "inputs" in case and "reference_outputs" in case and "dry_run_output" in case
    assert counts == {
        "security_review": 16,
        "code_review": 14,
        "planner_quality": 12,
        "epic_architect": 8,
        "implementer_e2e": 6,
        "test_author_mutation": 5,
        "repair_loop": 5,
    }

    with pytest.raises(ValueError, match="Unknown eval suite"):
        load_dataset("unknown_suite")


def test_evaluators_cover_all_positive_and_negative_branches():
    review_ref = {
        "expected_status": "failed",
        "expected_path": "src/app/tasks.py",
        "defect_keywords": ["sql", "injection"],
        "criteria_count": 2,
    }
    clean_ref = {
        "expected_status": "passed",
        "expected_path": None,
        "defect_keywords": [],
        "criteria_count": 2,
    }

    # eval_schema_valid
    assert evaluators.eval_schema_valid({"_error": "timeout"}, review_ref)["score"] == 0.0
    assert evaluators.eval_schema_valid("not-a-dict", review_ref)["score"] == 0.0
    assert evaluators.eval_schema_valid({"status": "bad"}, review_ref)["score"] == 0.0
    valid_review = {
        "status": "failed",
        "summary": "Found SQL injection",
        "findings": ["src/app/tasks.py:2 SQL injection via string interpolation"],
        "advisories": [],
        "criteria": ["AC-1", "AC-2"],
    }
    assert evaluators.eval_schema_valid(valid_review, review_ref)["score"] == 1.0

    # eval_review_verdict
    assert evaluators.eval_review_verdict({"status": "bad"}, review_ref)["score"] == 0.0
    assert evaluators.eval_review_verdict(valid_review, review_ref)["score"] == 1.0
    assert (
        evaluators.eval_review_verdict({**valid_review, "status": "passed"}, review_ref)["score"] == 1.0
    )  # findings coerce to failed
    assert (
        evaluators.eval_review_verdict({**valid_review, "status": "passed", "findings": []}, review_ref)[
            "score"
        ]
        == 0.0
    )

    # eval_defect_recall
    assert evaluators.eval_defect_recall({"status": "bad"}, review_ref)["score"] == 0.0
    assert evaluators.eval_defect_recall(valid_review, review_ref)["score"] == 1.0
    assert (
        evaluators.eval_defect_recall({**valid_review, "findings": ["other.py SQL injection"]}, review_ref)[
            "score"
        ]
        == 0.0
    )
    assert (
        evaluators.eval_defect_recall(
            {**valid_review, "findings": ["src/app/tasks.py style issue"]}, review_ref
        )["score"]
        == 0.0
    )
    assert (
        evaluators.eval_defect_recall({**valid_review, "status": "passed", "findings": []}, clean_ref)[
            "score"
        ]
        == 1.0
    )
    assert evaluators.eval_defect_recall(valid_review, clean_ref)["score"] == 0.0

    # eval_criteria_coverage
    assert evaluators.eval_criteria_coverage({"status": "bad"}, review_ref)["score"] == 0.0
    assert evaluators.eval_criteria_coverage(valid_review, review_ref)["score"] == 1.0
    assert (
        evaluators.eval_criteria_coverage({**valid_review, "criteria": ["AC-1"]}, review_ref)["score"] == 0.0
    )

    # Planner evaluators
    plan_ref_ambig = {"expect_questions": True, "criteria": ["C1", "C2"]}
    plan_ref_clear = {"expect_questions": False, "criteria": ["C1", "C2"]}
    valid_plan = {
        "steps": ["Step 1"],
        "risks": [],
        "questions": [],
        "decisions": ["Use convention"],
        "acceptance_tests": [
            {"criterion_id": "AC-1", "tests": ["test 1"]},
            {"criterion_id": "AC-2", "tests": ["test 2"]},
        ],
    }
    ambig_plan = {
        **valid_plan,
        "decisions": [],
        "questions": [{"question": "Q?", "impact": "Data loss", "why_no_safe_default": "No SLA"}],
    }
    assert evaluators.eval_schema_valid(valid_plan, plan_ref_clear)["score"] == 1.0
    assert evaluators.eval_schema_valid({"steps": []}, plan_ref_clear)["score"] == 0.0
    assert evaluators.eval_schema_valid({"steps": ["s"]}, plan_ref_clear)["score"] == 0.0
    assert (
        evaluators.eval_schema_valid(
            {"status": "passed", "summary": "ok", "findings": [], "criteria": ["c1"]}, review_ref
        )["score"]
        == 1.0
    )
    assert evaluators.eval_schema_valid({"status": "passed", "findings": []}, review_ref)["score"] == 0.0
    assert evaluators.eval_planner_ac_mapping(valid_plan, plan_ref_clear)["score"] == 1.0
    assert (
        evaluators.eval_planner_ac_mapping(
            {**valid_plan, "acceptance_tests": valid_plan["acceptance_tests"][:1]}, plan_ref_clear
        )["score"]
        == 0.0
    )
    assert evaluators.eval_planner_question_discipline({"steps": []}, plan_ref_clear)["score"] == 0.0
    assert evaluators.eval_planner_question_discipline(ambig_plan, plan_ref_ambig)["score"] == 1.0
    assert evaluators.eval_planner_question_discipline(valid_plan, plan_ref_ambig)["score"] == 0.0
    assert evaluators.eval_planner_question_discipline(valid_plan, plan_ref_clear)["score"] == 1.0
    assert evaluators.eval_planner_question_discipline(ambig_plan, plan_ref_clear)["score"] == 0.0
    assert (
        evaluators.eval_planner_question_discipline({**valid_plan, "decisions": []}, plan_ref_clear)["score"]
        == 0.0
    )


def test_dry_run_and_report_and_cli(tmp_path, monkeypatch, capsys):
    results = [run_suite(suite, mode="dry-run") for suite in SUITES]
    for res in results:
        assert res["false_positive_rate"] == 0.0
        assert all(
            v
            == (
                0.0
                if k
                in {"impl_acceptance_pass", "mutation_catch_rate", "repair_fix_rate", "repair_no_regression"}
                else 100.0
            )
            for k, v in res["metrics"].items()
        )

    report = render_markdown_report(results)
    assert "security_review" in report and "planner_quality" in report

    with pytest.raises(ValueError, match="Unsupported eval mode"):
        run_suite("security_review", mode="bogus")  # type: ignore[arg-type]

    monkeypatch.delenv("LANGSMITH_API_KEY", raising=False)
    with pytest.raises(GateError, match="LANGSMITH_API_KEY"):
        run_suite("security_review", mode="live")

    cli_path = Path(__file__).resolve().parents[1] / "scripts" / "run_evals.py"
    spec = importlib.util.spec_from_file_location("run_evals_cli", cli_path)
    assert spec and spec.loader
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)

    monkeypatch.setattr(cli, "push_prompts_to_hub", lambda: [{"name": "a"}])
    report_path = tmp_path / "latest.md"
    rc = cli.main(["--suite", "all", "--mode", "dry-run", "--report", str(report_path), "--push-prompts"])
    assert rc == 0
    assert report_path.exists()
    out = capsys.readouterr().out
    assert "Synced 1 prompts" in out and "Wrote evaluation report" in out

    rc_single = cli.main(["--suite", "security_review", "--mode", "dry-run"])
    assert rc_single == 0


def test_live_eval_mode_with_mocked_langsmith_and_model(monkeypatch):
    monkeypatch.setattr(eval_runner, "configuration", lambda: (_ for _ in ()).throw(GateError("no env")))
    cfg = eval_runner._eval_model_config("openai", "gpt-5.4-2026-03-05", reasoning_effort="low")
    assert cfg["roles"]["security_review"]["reasoning_effort"] == "low"

    class FakeClient:
        def __init__(self, has_ds=False):
            self.has_ds = has_ds
            self.created_examples = []

        def has_dataset(self, *, dataset_name):
            return self.has_ds

        def read_dataset(self, *, dataset_name):
            return SimpleNamespace(id="ds-1")

        def create_dataset(self, *, dataset_name, description):
            return SimpleNamespace(id="ds-1")

        def list_examples(self, *, dataset_id):
            return [SimpleNamespace(metadata={"case_id": "sec-01-sql-injection"})] if self.has_ds else []

        def create_examples(self, *, inputs, outputs, metadata, dataset_id):
            self.created_examples.extend(metadata)

    # Mock evaluate() in langsmith.evaluation
    def make_fake_evaluate(raise_on_second=False):
        def fake_evaluate(target, *, data, evaluators, experiment_prefix, metadata, max_concurrency, client):
            cases = load_dataset(
                "epic_architect"
                if "epic" in data
                else "planner_quality"
                if "planner" in data
                else "security_review"
            )
            rows = []
            for idx, case in enumerate(cases[:2]):
                inp = (
                    {**case["inputs"], "requirement": "bad trigger"}
                    if (raise_on_second and idx == 1)
                    else case["inputs"]
                )
                out = target(inp)
                eval_res = [SimpleNamespace(**ev(out, case["reference_outputs"])) for ev in evaluators]
                rows.append(
                    {
                        "example": SimpleNamespace(
                            id=f"ex-{idx}",
                            metadata={"case_id": case["id"], "description": case["description"]},
                            outputs=case["reference_outputs"],
                        ),
                        "evaluation_results": {"results": eval_res},
                    }
                )

            class FakeExp(list):
                experiment_name = f"{experiment_prefix}-001"

            return FakeExp(rows)

        return fake_evaluate

    # Review live eval run (new dataset + model error fallback)
    def fake_complete(self, role, instructions, context):
        if "bad" in str(context):
            raise RuntimeError("transient error")
        return (
            {
                "status": "failed",
                "summary": "Detected",
                "findings": ["src/app/tasks.py SQL injection"],
                "advisories": [],
                "criteria": ["AC-1", "AC-2"],
            },
            {"usage": {"total_tokens": 120}},
        )

    monkeypatch.setattr(eval_runner.Model, "complete", fake_complete)
    monkeypatch.setattr("langsmith.evaluation.evaluate", make_fake_evaluate(raise_on_second=True))
    res = run_suite("security_review", mode="live", client=FakeClient(has_ds=False))
    assert res["mode"] == "live"
    assert res["total"] == 2
    assert res["total_tokens"] == 120

    # Planner live eval run (existing dataset sync skips already-uploaded case)
    def fake_planner_complete(self, role, instructions, context):
        return (
            {
                "steps": ["Check SLA"],
                "risks": [],
                "questions": [{"question": "Days?", "impact": "Data loss", "why_no_safe_default": "Missing"}],
                "decisions": [],
                "acceptance_tests": [
                    {"criterion_id": "AC-1", "tests": ["t1"]},
                    {"criterion_id": "AC-2", "tests": ["t2"]},
                ],
            },
            {"usage": {"total_tokens": 90}},
        )

    monkeypatch.setattr(eval_runner.Model, "complete", fake_planner_complete)
    monkeypatch.setattr("langsmith.evaluation.evaluate", make_fake_evaluate(raise_on_second=False))
    client2 = FakeClient(has_ds=True)
    res2 = run_suite("planner_quality", mode="live", client=client2)
    assert res2["total"] == 2 and res2["total_tokens"] == 180
    assert len(client2.created_examples) == 12

    # Verify run_suite(mode="live") constructs default Client when LANGSMITH_API_KEY is set
    monkeypatch.setenv("LANGSMITH_API_KEY", "lsv2_pt_" + "q" * 20)
    monkeypatch.setattr("langsmith.Client", lambda: client2)
    monkeypatch.setattr(
        eval_runner,
        "configuration",
        lambda: {
            "roles": {},
            "max_output_tokens": 2048,
            "max_calls": 7,
            "max_repairs": 2,
            "max_context_bytes": 240000,
            "prompt_version": "v24",
        },
    )
    res3 = run_suite("planner_quality", mode="live")
    assert res3["total"] == 2

    # Verify false_positive_rate calculation for review and planner suites
    review_summary = eval_runner._summarize_case_scores(
        "security_review",
        [
            {
                "reference_outputs": {"expected_status": "passed"},
                "scores": {"review_verdict": {"score": 0.0}},
            }
        ],
        [10.0],
        [50],
    )
    assert review_summary["false_positive_rate"] == 100.0
    planner_summary = eval_runner._summarize_case_scores(
        "planner_quality",
        [
            {
                "reference_outputs": {"expect_questions": False},
                "scores": {"planner_question_discipline": {"score": 0.0}},
            }
        ],
        [5.0],
        [25],
    )
    assert planner_summary["false_positive_rate"] == 100.0

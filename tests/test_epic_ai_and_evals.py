"""Tests for Epic AI grounding, normalization, active pre-mortem propagation, and epic_architect evals."""

from __future__ import annotations

import os
from copy import deepcopy
from types import SimpleNamespace

import pytest
from psycopg.types.json import Jsonb
from sdlc_platform.backlog import store as backlog
from sdlc_platform.backlog import worker
from sdlc_platform.backlog.models import as_ticket
from sdlc_platform.epics import store
from sdlc_platform.epics.models import Proposal
from sdlc_platform.evals import evaluators, load_dataset, render_markdown_report, run_suite
from sdlc_platform.evals import runner as eval_runner
from sdlc_platform.live import activities
from sdlc_platform.storage import connection, migrate


def test_build_planning_context_scopes_monorepo_prioritizes_and_caps_budget() -> None:
    files = {
        "frontend/src/app.ts": "export const ui = 1;\n",
        "backend/README.md": "Backend docs",
        "backend/Billing.csproj": "<Project />",
        "backend/docs/adr-01.md": "ADR notes",
        "backend/src/Billing.cs": "class Invoice {}\n",
        "backend/tests/BillingTests.cs": "class Tests {}\n",
        "backend/assets/logo.bin": "ignore-binary-suffix",
    }
    repo_profile = {
        "stack_adapter": "dotnet-xunit",
        "workspace_root": "backend",
    }
    tree, selected = worker.build_planning_context(files, repo_profile)
    assert "frontend/src/app.ts" not in tree
    assert "README.md" in tree and "README.md" in selected
    assert "Billing.csproj" in selected
    assert "docs/adr-01.md" in selected
    assert "src/Billing.cs" in selected
    assert "tests/BillingTests.cs" in selected
    assert "assets/logo.bin" in tree and "assets/logo.bin" not in selected

    # Budget cutoff stops early once max_total_chars is reached
    _, capped = worker.build_planning_context(files, repo_profile, max_total_chars=20)
    assert sum(len(v) for v in capped.values()) <= 20
    assert list(capped) == ["Billing.csproj", "README.md"]


def test_normalize_ai_proposal_cleans_whitespace_lists_and_blocked_by() -> None:
    assert worker.normalize_ai_proposal("not-a-dict") == "not-a-dict"
    raw = {
        "questions": ["  Question 1?  ", "", 123, "   "],
        "rationale": "  " + ("x" * 2100) + "  ",
        "tickets": [
            "raw-entry",
            {
                "key": "  T1  ",
                "priority": " High ",
                "size": "small",
                "duplicate_notes": "  note  ",
                "likely_files": ["  src/a.py  ", "", None],
                "blocked_by": [{"key": " T0 ", "reason": "  Prerequisite step  "}, "raw-dep"],
                "draft": {
                    "title": "  Add endpoint  ",
                    "requirement": "  Expose GET /x  ",
                    "acceptance_criteria": ["  Returns 200  ", ""],
                    "out_of_scope": "  Auth  ",
                    "dependencies": "  None ",
                    "constraints": "  Keep tests ",
                    "questions": ["   ", "  Clarify?  "],
                    "blocked_by": [{"item_id": "invented", "revision": 1, "reason": "noise"}],
                },
            },
            {
                "key": "T2",
                "size": "   ",
                "draft": {
                    "title": "Second story",
                    "requirement": "Handle second step cleanly.",
                    "acceptance_criteria": ["Returns HTTP 200"],
                },
            },
            {
                "key": "T3",
                "size": "XL",
                "draft": {
                    "title": "Oversized story",
                    "requirement": "Rejected by strict Proposal schema.",
                    "acceptance_criteria": ["Never bypasses validation"],
                },
            },
        ],
        "risks": [
            "raw-risk",
            {
                "failure": "  Race  ",
                "mitigation": "  Lock  ",
                "verification": "  Test  ",
                "owner": "  Eng  ",
                "severity": " HIGH ",
                "affects": [" T1 ", ""],
            },
            {
                "failure": "Non list",
                "mitigation": "Handle gracefully",
                "verification": "Test",
                "owner": "Eng",
                "severity": "low",
                "affects": "T1",
            },
        ],
    }
    normalized = worker.normalize_ai_proposal(raw)
    assert normalized["questions"] == ["Question 1?"]
    assert len(normalized["rationale"]) == 2000
    t = normalized["tickets"][1]
    assert t["key"] == "T1"
    assert t["priority"] == "high"
    assert t["size"] == "S"
    assert t["blocked_by"][0] == {"key": "T0", "reason": "Prerequisite step"}
    assert t["duplicate_notes"] == "note"
    assert t["likely_files"] == ["src/a.py"]
    assert t["draft"]["title"] == "Add endpoint"
    assert t["draft"]["blocked_by"] == []
    assert t["draft"]["questions"] == ["Clarify?"]
    assert normalized["tickets"][2]["size"] is None
    assert normalized["tickets"][3]["size"] == "XL"
    assert normalized["risks"][1]["severity"] == "high"
    assert normalized["risks"][1]["affects"] == ["T1"]
    with pytest.raises(worker.ValidationError):
        Proposal.model_validate({"tickets": [normalized["tickets"][3]]})


def test_scoped_process_surfaces_validation_error_count(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(worker, "draft_with_ai", lambda job: Proposal.model_validate({"tickets": "bad"}))
    recorded: list[tuple[str, dict]] = []
    monkeypatch.setattr(
        worker.store, "finish", lambda job, status, payload: recorded.append((status, payload))
    )
    worker.scoped_process({"id": "j1", "kind": "epic_ai", "payload": {}})
    assert recorded[0][0] == "failed"
    assert "schema validation" in recorded[0][1]["message"]

    def crash(_job):
        raise RuntimeError("boom")

    monkeypatch.setattr(worker, "draft_with_ai", crash)
    worker.scoped_process({"id": "j2", "kind": "epic_ai", "payload": {}})
    assert "Operation failed" in recorded[1][1]["message"]


def test_materialize_attaches_epic_risks_and_live_prepare_forwards_them(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    url = os.environ.get("TICKET_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Disposable PostgreSQL required")
    monkeypatch.setenv("DATABASE_URL", url)
    migrate()
    with connection() as c:
        c.execute(
            "TRUNCATE epics,epic_versions,backlog_items,backlog_versions,backlog_jobs,backlog_sessions,backlog_requests,backlog_issue_links,ticket_intakes,external_tickets,run_snapshots"
        )

    goal = {
        "title": "Risk-aware tasks",
        "outcome": "Deliver safe endpoints with pre-mortem guardrails.",
        "success_criteria": ["Endpoints preserve store invariants"],
    }
    proposal = {
        "questions": [],
        "tickets": [
            {
                "key": "T1",
                "draft": {
                    "title": "Create item",
                    "requirement": "Allow creating stored items safely.",
                    "acceptance_criteria": ["Returns HTTP 201 with JSON"],
                },
                "size": "S",
                "likely_files": ["src/api.py"],
            },
            {
                "key": "T2",
                "draft": {
                    "title": "Read item",
                    "requirement": "Read stored item safely.",
                    "acceptance_criteria": ["Returns HTTP 200 with JSON"],
                },
                "blocked_by": [{"key": "T1", "reason": "Requires create endpoint"}],
            },
        ],
        "risks": [
            {
                "failure": "Global high risk",
                "mitigation": "Hold lock cleanly",
                "verification": "Concurrency test",
                "owner": "Engineer",
                "severity": "high",
                "affects": [],
            },
            {
                "failure": "Targeted medium risk",
                "mitigation": "Check 404 path",
                "verification": "Boundary test",
                "owner": "Tester",
                "severity": "medium",
                "affects": ["T2"],
            },
        ],
    }
    e = store.create(goal, "o/r")
    store.change(e["id"], 1, "edit", goal, proposal)
    store.change(e["id"], 2, "ready")
    store.change(e["id"], 2, "approve", confirmed=True)
    mat = store.materialize(e["id"], 2)

    first_item = backlog.get(mat["items"][0])
    second_item = backlog.get(mat["items"][1])
    assert len(first_item["epic_risks"]) == 1
    assert first_item["epic_risks"][0]["failure"] == "Global high risk"
    assert len(second_item["epic_risks"]) == 2

    ticket_obj = as_ticket(second_item)
    assert len(ticket_obj.epic_risks) == 2
    assert first_item["epic_scope"] == {
        "revision": 2,
        "current_key": "T1",
        "siblings": [
            {
                "key": "T2",
                "title": "Read item",
                "requirement_excerpt": "Read stored item safely.",
                "depends_on": ["T1"],
            }
        ],
    }
    assert ticket_obj.epic_scope == second_item["epic_scope"]
    assert ticket_obj.epic_scope["siblings"][0]["key"] == "T1"

    # Unblock T2 by recording a confirmed merge for T1 before live_prepare
    with connection() as c:
        c.execute(
            "INSERT INTO run_snapshots(id,revision,payload) VALUES(%s,1,%s)",
            (
                "run-" + first_item["id"],
                Jsonb(
                    {
                        "state": "pr_merged",
                        "mode": "live",
                        "backlog_item_id": first_item["id"],
                        "approved_revision": first_item["revision"],
                    }
                ),
            ),
        )

    # Verify live_prepare & model_context carry epic_risks forward
    class DummyGH:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def base(self):
            return {"sha": "b" * 40, "tree": "t" * 40}

        def files(self, tree):
            return {"src/api.py": "x = 1\n", "pyproject.toml": "[project]\nname='x'\n"}

        def issue(self, num):
            return None

        def fresh(self, ctx):
            return None

    repo_prof = {
        "id": "p",
        "repository": "o/r",
        "branch": "main",
        "manifest_hashes": {},
        "allowed_paths": ["src/**"],
        "protected_paths": [],
        "max_calls": 7,
        "max_repairs": 2,
        "max_context_bytes": 180000,
        "max_completion_tokens": 24000,
    }
    monkeypatch.delenv("SDLC_REPOSITORY_REGISTRY", raising=False)
    monkeypatch.setattr(activities, "GitHub", DummyGH)
    monkeypatch.setattr(activities, "profile", lambda: repo_prof)
    monkeypatch.setattr("sdlc_platform.tickets.broker.profile", lambda: repo_prof)
    monkeypatch.setattr(activities, "validate_run_configuration", lambda cfg: None)
    monkeypatch.setattr(activities, "validate_model_access", lambda cfg: None)
    monkeypatch.setattr(activities, "image_id", lambda: "sha256:" + "a" * 64)
    monkeypatch.setattr(
        activities,
        "verify",
        lambda files, orig, sha: [
            {"kind": k, "status": "passed", "tests": 1, "candidate": sha}
            for k in ("lint", "unit_tests", "regression_tests")
        ],
    )
    monkeypatch.setattr(activities.activity, "in_activity", lambda: False)
    monkeypatch.setattr(
        activities.activity,
        "info",
        lambda: SimpleNamespace(workflow_id="wf-1", workflow_run_id="wr-1", activity_id="act-1", attempt=1),
    )
    monkeypatch.setattr(
        activities.tracing,
        "ensure_root_run",
        lambda *a, **kw: None,
    )
    monkeypatch.setattr(
        activities.Model,
        "complete",
        lambda self, role, instr, ctx: (
            {
                "steps": ["Implement GET"],
                "risks": [],
                "acceptance_tests": [{"criterion_id": "AC-1", "tests": ["Test GET"]}],
                "questions": [],
            },
            {"role": role},
        ),
    )
    prep = activities.live_prepare(
        {
            "title": ticket_obj.title,
            "requirement": ticket_obj.body,
            "criteria": ticket_obj.acceptance_criteria,
            "_external_ticket": {**ticket_obj.model_dump(), "epic_scope": {"current_key": "forged"}},
            "_model_config": {
                "roles": {
                    r: {"provider": "openai", "model": "gpt-4.1"}
                    for r in ("planner", "implementer", "test_author", "code_review", "security_review")
                },
                "max_output_tokens": 1200,
                "max_calls": 7,
                "max_repairs": 2,
                "max_context_bytes": 180000,
                "prompt_version": "test",
            },
        }
    )
    assert len(prep["context"]["epic_risks"]) == 2
    mc = activities.model_context(prep["context"])
    assert len(mc["epic_risks"]) == 2
    assert mc["approved_epic_snapshot"] == second_item["epic_scope"]


def test_extension_conflicts_only_flag_new_tests():
    closed = "assert len(parameters) == 3\nassert set(parameters) == {'status','offset','limit'}"
    context = {"files": {"tests/test_original.py": closed}}
    files = {
        **context["files"],
        "src/api.py": closed,
        "tests/test_status.py": closed,
        "tests/test_search.py": "for path, methods in paths.items():\n    assert not other_q",
        "tests/test_valid.py": "assert {'status','offset','limit'} <= parameters.keys()\nassert set(response) == {'id'}",
    }
    hints = activities.contract_review_hints(context, files)
    assert [(h["path"], h["line"]) for h in hints] == [
        ("tests/test_search.py", 1),
        ("tests/test_status.py", 1),
        ("tests/test_status.py", 2),
    ]
    assert len(activities.contract_review_hints(context, {"tests/test_many.py": (closed + "\n") * 10})) == 8


def test_epic_architect_evaluators_and_live_runner(monkeypatch: pytest.MonkeyPatch) -> None:
    cases = load_dataset("epic_architect")
    assert len(cases) == 8
    clear_case = cases[1]
    ambig_case = cases[0]
    clear_out = deepcopy(clear_case["dry_run_output"])

    # eval_schema_valid & positive evaluator branches
    assert evaluators.eval_schema_valid(clear_out, clear_case["reference_outputs"])["score"] == 1.0
    assert evaluators.eval_epic_dag_valid({"bad": 1}, clear_case["reference_outputs"])["score"] == 0.0
    assert (
        evaluators.eval_epic_dag_valid(ambig_case["dry_run_output"], ambig_case["reference_outputs"])["score"]
        == 1.0
    )
    assert evaluators.eval_epic_dag_valid(clear_out, clear_case["reference_outputs"])["score"] == 1.0

    # Missing risk & ungrounded file fail eval_epic_risk_and_grounding
    assert (
        evaluators.eval_epic_risk_and_grounding({"bad": 1}, clear_case["reference_outputs"])["score"] == 0.0
    )
    no_risks = {**clear_out, "risks": []}
    assert evaluators.eval_epic_risk_and_grounding(no_risks, clear_case["reference_outputs"])["score"] == 0.0
    bad_files = deepcopy(clear_out)
    bad_files["tickets"][0]["likely_files"] = ["nonexistent/file.py"]
    assert evaluators.eval_epic_risk_and_grounding(bad_files, clear_case["reference_outputs"])["score"] == 0.0
    assert evaluators.eval_epic_risk_and_grounding(clear_out, clear_case["reference_outputs"])["score"] == 1.0

    # Question discipline positive & false-positive branches
    assert (
        evaluators.eval_epic_question_discipline({"bad": 1}, clear_case["reference_outputs"])["score"] == 0.0
    )
    assert (
        evaluators.eval_epic_question_discipline(
            ambig_case["dry_run_output"], ambig_case["reference_outputs"]
        )["score"]
        == 1.0
    )
    assert (
        evaluators.eval_epic_question_discipline(clear_out, clear_case["reference_outputs"])["score"] == 1.0
    )
    false_pos = {**clear_out, "questions": ["Unnecessary question?"]}
    assert (
        evaluators.eval_epic_question_discipline(false_pos, clear_case["reference_outputs"])["score"] == 0.0
    )

    # Runner dry-run, live prompt/context, FPR summary, and Markdown report
    dry = run_suite("epic_architect", mode="dry-run")
    assert dry["metrics"]["epic_dag_valid"] == 100.0
    assert "epic_dag_valid" in render_markdown_report([dry]) or "100.0%" in render_markdown_report([dry])

    role, instr, ctx = eval_runner._build_prompt_and_context(
        "epic_architect",
        clear_case["inputs"],
        model_config={"roles": {}},
    )
    assert role == "planner" and "repository_tree" in instr and "repository_tree" in ctx

    summary = eval_runner._summarize_case_scores(
        "epic_architect",
        [
            {
                "reference_outputs": {"expect_epic_questions": False},
                "scores": {"epic_question_discipline": {"score": 0.0}},
            }
        ],
        [12.0],
        [100],
    )
    assert summary["false_positive_rate"] == 100.0

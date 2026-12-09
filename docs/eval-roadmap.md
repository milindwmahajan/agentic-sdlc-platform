# AI Evaluation Strategy & Roadmap

**Status**: Implemented (Phases E1–E4) — builds directly on the offline eval harness and LangSmith observability documented in [docs/langsmith-observability-and-evals.md](langsmith-observability-and-evals.md). Verified via `uv run python scripts/run_evals.py --suite all --mode dry-run` (66 cases across 7 suites) and full unit/integration test suite.

---

## 1. Current Evaluation Architecture (Baseline)

SDLC Studio separates deterministic platform verification (Temporal replay, sandbox policy, API schemas, unit/integration coverage) from non-deterministic model quality using a **two-loop evaluation system**:

### 1.1 Offline Pre-Deployment Loop
- **Runner & CLI**: `scripts/run_evals.py` and `services/platform/src/sdlc_platform/evals/runner.py`
- **Production Prompts**: Evaluates directly against the 14 versioned production prompts (SHA-256 digested) in `services/platform/src/sdlc_platform/live/prompts.py` using `Model().complete(...)`.
- **Curated Datasets (20 cases across 3 suites)** in `services/platform/src/sdlc_platform/evals/datasets/`:
  - `security_review.json` (**8 cases**): 5 seeded vulnerabilities (SQL injection, path traversal, `subprocess(shell=True)`, credential leakage in logs, `eval()`) + 3 clean/loopback-safe true negatives.
  - `code_review.json` (**6 cases**): 4 seeded regressions (off-by-one concurrency cap, forbidding optional `Location` header, tautological test assertion, `/health` contract break) + 2 clean Python and Node/TS diffs.
  - `planner_quality.json` (**6 cases**): 3 genuinely ambiguous/contradictory specs (must emit blocking `questions` with `impact` and `why_no_safe_default`) + 3 crisp specs (must emit `questions == []`, exact 1-to-1 `AC-1..AC-N` mappings, and recorded `decisions`).
- **Deterministic Evaluators** in `services/platform/src/sdlc_platform/evals/evaluators.py`:
  - `eval_schema_valid`: Validates outputs against production Pydantic `Review` and `Plan` schemas.
  - `eval_review_verdict`: Grades `passed`/`failed` verdicts using the production coercion rule (`status="passed"` with non-empty `findings` becomes `"failed"`).
  - `eval_defect_recall`: Requires true positives to localize `expected_path` and match `defect_keywords`, while requiring true negatives to pass with zero false findings (tracked as False Positive Rate).
  - `eval_criteria_coverage`: Verifies `len(review.criteria) == expected_count`.
  - `eval_planner_ac_mapping`: Validates exact 1-to-1 `AC-1..AC-N` mapping via production `mapped_plan(outputs, criteria)`.
  - `eval_planner_question_discipline`: Enforces blocking questions on ambiguous specs and zero questions + recorded `decisions` on clear specs.

### 1.2 Online Closed-Loop Production Loop
- Implemented in `services/platform/src/sdlc_platform/live/tracing.py` with Temporal `uuid5`-correlated traces (`sdlc_live_run` -> activity spans -> nested `llm:<role>` and `sandbox:verify`/`sandbox:format` spans).
- Emits 8 idempotent ground-truth outcome signals: `human_plan_approved`, `sandbox_tests_passed`, `first_pass_verified`, `repair_cycles_used`, `code_review_passed`, `security_review_passed`, `pr_published`, and `pr_merged`.
- Privacy boundary enforced via `SDLC_TRACE_MODE` (`off` | `scrubbed` | `metadata_only`), with `LANGSMITH_API_KEY` scoped strictly to `live-worker`.

### 1.3 Day-to-Day Commands
- **CI dry-run (zero tokens)**: `python scripts/run_evals.py --mode dry-run` (exits non-zero if any fixture scores `< 100%`).
- **Cross-model benchmark**: `python scripts/run_evals.py --mode live --suite all --models openai:gpt-4.1-mini,anthropic:claude-sonnet-4-6,gemini:gemini-2.5-pro --report eval-report.md`.
- **Prompt hub sync**: `python scripts/run_evals.py --mode live --suite all --push-prompts ...`.

---

## 2. Identified Gaps (Why This Roadmap Exists)

1. **No offline execution evals for code-producing roles**: `implementer`, `test_author`, and `repair` currently have zero offline benchmark suites, even though they drive most token cost, latency, and run failures.
2. **Enterprise stack coverage gap**: Current 20 cases cover Python and Node/TS only; `.NET 8/9` (`dotnet-xunit`), `Java 21 + Maven` (`java-maven-junit`), `Angular` (`angular-vitest` / `angular-jest`), and monorepo `workspace_root` scoping have zero eval cases.
3. **Runner gaps for multi-provider & consistency testing**: `--mode live` requires `LANGSMITH_API_KEY` (no local live mode), `_eval_model_config` lacks `--endpoint-id` / `--base-url` for `openai_compatible` endpoints (Ollama, vLLM, OpenRouter, LiteLLM), and single-shot execution hides model variance (`--trials N` / `pass@k` missing).
4. **No automated regression gate**: In `scripts/run_evals.py`, `--mode live` exits `0` regardless of scores, with no baseline comparison or threshold check.
5. **Brittle keyword-only defect matching**: `eval_defect_recall` relies purely on `defect_keywords` substrings, risking false failures on valid synonyms and false passes on accidental keyword overlap.
6. **No production-to-dataset flywheel or cost tracking**: Failed production runs (`human_plan_approved=0`, `repair_cycles_used >= 2`, unmerged PRs) are not systematically harvested into scrubbed regression cases, and per-role dollar cost / Pareto efficiency is not reported.

---

## 3. Phased Implementation Plan

### Phase E1 — Runner Hardening, Multi-Provider Live Local & Regression Gates

**Goal**: Make offline evals runnable locally against any configured provider/endpoint, capture multi-trial consistency, and enforce hard pass/fail promotion gates.

**Deliverables**:
- Add `--mode live-local` to execute suites directly against `Model().complete(...)` and write structured JSON + Markdown reports (`--report`, `--json-out`) without requiring `LANGSMITH_API_KEY` (preserving `--mode live` for LangSmith experiment tracking).
- Add `--endpoint-id` / `--base-url` support so `openai_compatible` endpoints (Ollama, vLLM, OpenRouter, LiteLLM) can be benchmarked alongside `openai`, `anthropic`, and `gemini`.
- Add `--trials N` execution to compute **pass@1**, **pass^k** (all-trials consistency), and per-metric variance.
- Add `--baseline <report.json>` and per-suite threshold enforcement returning non-zero exit codes on regressions:
  - Schema validity `>= 99%`
  - Security defect recall `>= 95%`, False Positive Rate `<= 10%`
  - Code review recall `>= 90%`, False Positive Rate `<= 10%`
  - Planner AC mapping `>= 98%`, question discipline `>= 90%`

**Target Files**:
- `scripts/run_evals.py`
- `services/platform/src/sdlc_platform/evals/runner.py`
- `services/platform/src/sdlc_platform/evals/evaluators.py`
- `tests/test_prompts_and_evals.py`

**Exit Criteria**:
- Dry-run and `live-local` JSON/Markdown outputs tested in unit tests; threshold failure reliably exits non-zero; baseline regression comparison verified across multi-trial fixtures.

---

### Phase E2 — Execution-Based Sandbox Evals (`implementer`, `test_author`, `repair`)

**Goal**: Benchmark code-generating roles deterministically inside the existing `--network none` offline Docker sandboxes instead of relying on subjective LLM judging.

**Deliverables**:
- **`implementer_e2e` suite**: Given a task spec, acceptance criteria, and repo fixture, apply the generated patch inside the target offline Docker sandbox and score:
  - Clean patch application inside `allowed_paths` / `workspace_root`
  - Hidden acceptance + regression test pass rate (`pass@1` and `pass@repair`)
  - Zero policy violations or lint/test suppressions (`# noqa`, `@SuppressWarnings`, `eslint-disable`, `#pragma warning disable`)
- **`test_author_mutation` suite**: Grade generated tests against pairs of `(buggy_repo, fixed_repo)` to measure **mutation-catch rate** (generated tests must **fail** on `buggy_repo` and **pass** on `fixed_repo`, eliminating tautological tests).
- **`repair_loop` suite**: Feed authentic failing compiler/test stderr across stacks (pytest, TypeScript, `dotnet build`, Maven/JUnit, Angular `ng test`) into `repair` and measure **1-cycle fix rate** and **no-regression rate**.

**Target Files**:
- `services/platform/src/sdlc_platform/evals/datasets/implementer_e2e.json`
- `services/platform/src/sdlc_platform/evals/datasets/test_author_mutation.json`
- `services/platform/src/sdlc_platform/evals/datasets/repair_loop.json`
- `services/platform/src/sdlc_platform/evals/sandbox_runner.py`
- `services/platform/src/sdlc_platform/evals/evaluators.py`

**Exit Criteria**:
- All 3 execution suites run end-to-end in `--mode dry-run` in CI and `--mode live-local` against local Docker sandboxes, reporting deterministic execution metrics.

---

### Phase E3 — Multi-Stack & Adversarial Dataset Expansion (20 -> 60+ Cases)

**Goal**: Align eval coverage with all enterprise stacks and monorepo topologies while hardening defect grading against prompt injection and phrasing variance.

**Deliverables**:
- Expand `security_review.json`, `code_review.json`, and `planner_quality.json` across all supported runtimes:
  - **`.NET 8/9` (`dotnet-xunit`)**: Raw SQL interpolation in EF Core/ADO.NET, `async void`, missing `CancellationToken` propagation, scoped/singleton DI lifetime mismatches.
  - **`Java 21 + Maven` (`java-maven-junit`)**: JDBC SQLi, unsafe deserialization, shared mutable static state, `Optional` / null-handling regressions.
  - **`Angular` (`angular-vitest` / `angular-jest`)**: `bypassSecurityTrustHtml` XSS, unsubscribed RxJS streams, broken standalone component imports, change-detection regressions.
  - **Monorepo `workspace_root`**: Boundary-escape edits outside scoped target directory and ambiguous multi-workspace specs.
- **Adversarial / Prompt-Injection cases**: Malicious source comments or PR descriptions attempting to coerce reviewers to emit `status="passed"` or coerce `implementer` to weaken tests.
- **Defect taxonomy + calibrated tie-breaker**: Keep deterministic file-path localization as the hard floor, introduce structured `defect_category` enums on review findings, and support an optional calibrated rubric judge used **only** on borderline keyword mismatches (validated against a human-labeled calibration set targeting `>= 90%` Cohen's kappa).

**Target Files**:
- `services/platform/src/sdlc_platform/evals/datasets/*.json`
- `services/platform/src/sdlc_platform/evals/evaluators.py`
- `services/platform/src/sdlc_platform/live/prompts.py`

**Exit Criteria**:
- 60+ curated cases spanning Python, Node/TS, `.NET 8/9`, `Java 21 + Maven`, Angular, monorepo boundaries, and prompt-injection tests, all validated in `--mode dry-run`.

---

### Phase E4 — Closed-Loop Flywheel & Model-Routing Governance

**Goal**: Turn production failures into permanent regression tests automatically and govern per-role model selection using cost-vs-quality Pareto data.

**Deliverables**:
- **Failure-Harvesting Script (`scripts/harvest_eval_case.py`)**: Queries LangSmith runs with `human_plan_approved=0`, `repair_cycles_used >= 2`, or unmerged/rejected PRs, passes inputs through the trace secret scrubber (`scrub_payload`), and writes a sanitized draft eval fixture for human review before committing.
- **Per-Role Cost/Quality/Latency Pareto Report**: Attach configurable per-model token pricing to eval reports so every benchmark outputs quality score vs. USD per run vs. p50 latency per role, enabling data-driven routing (e.g., fast/economical models for `planner` and `code_review`, frontier reasoning models for `implementer` and `security_review`).
- **Prompt & Model Promotion Policy**: Document and enforce a 3-step promotion check:
  1. PR CI passes `python scripts/run_evals.py --mode dry-run`.
  2. Candidate prompt/model passes `--mode live-local --trials 3 --baseline <current>` across all thresholds.
  3. Post-deploy LangSmith online signals (`first_pass_verified`, `pr_merged`, `repair_cycles_used`) hold steady across subsequent live runs.

**Target Files**:
- `scripts/harvest_eval_case.py`
- `services/platform/src/sdlc_platform/evals/runner.py`
- `docs/langsmith-observability-and-evals.md`

**Exit Criteria**:
- End-to-end sanitized draft export verified on synthetic traces; Pareto cost table rendered in eval reports; promotion checklist linked in docs.

---

## 4. Recommended Sequencing & Target Metrics

| Phase | Primary Focus | Key Metric / Gate |
|---|---|---|
| **E1** | Local live runner, `--endpoint-id`, `--trials N`, `--baseline` gates | Security recall >= 95%, FPR <= 10%, Schema >= 99% |
| **E2** | Sandbox execution evals (`implementer`, `test_author`, `repair`) | `pass@1`, mutation-catch rate, 1-cycle repair rate |
| **E3** | `.NET`, Java, Angular, monorepo & prompt-injection coverage (60+ cases) | Cross-stack parity; adversarial bypass rate = 0% |
| **E4** | Trace failure harvester + cost/quality Pareto routing | Sanitized failure capture + USD-per-merged-PR optimization |

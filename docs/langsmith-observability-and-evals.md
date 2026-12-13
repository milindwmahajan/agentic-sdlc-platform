# LangSmith Observability, Closed-Loop Feedback & Offline Evals

SDLC Studio integrates **LangSmith** natively with its Temporal + FastAPI + Docker sandbox architecture—preserving zero LangChain/LangGraph dependencies and keeping all repository trust boundaries intact.

## Setup (Opt-In)

Tracing is **disabled by default**. To enable it in the privileged `live-worker`, add the following to `.secrets/live.env` (never commit this file):

```sh
LANGSMITH_TRACING=true
LANGSMITH_API_KEY=lsv2_...
LANGSMITH_PROJECT=agentic-sdlc-platform
LANGSMITH_ENDPOINT=https://api.smith.langchain.com
SDLC_TRACE_MODE=scrubbed
```

Then rebuild and restart with `uv run python scripts/deploy.py`. **System Health** displays `LangSmith tracing: Active (scrubbed) · agentic-sdlc-platform`, and traced live runs expose a **View Trace in LangSmith ↗** link in the Run Timeline panel.

## Privacy & Trust Boundaries

| Mode (`SDLC_TRACE_MODE`) | Behavior |
|---|---|
| `off` | Zero network calls to LangSmith. |
| `scrubbed` *(default when enabled)* | Sends hierarchical spans with recursive secret redaction (OpenAI/Anthropic/GitHub/LangSmith keys, Bearer headers, DB credentials, PEM blocks, runtime env secrets) and 64 KB per-field caps. |
| `metadata_only` | Strips all prompts, repository source files, and generated contents; records only role, provider, model, token usage, latency, file counts, and pass/fail status. |

- `LANGSMITH_API_KEY` is mounted **only** in `live-worker`, never in `api`, `dashboard`, or disposable sandbox containers.
- All tracing calls are fail-safe: LangSmith outages emit an allowlisted `langsmith_trace_failed` diagnostic event and never fail runs or trigger paid retries.

## Trace Hierarchy & Closed-Loop Feedback

Each live run correlates across Temporal activities using deterministic `uuid5` trace IDs:
1. Root `chain` run (`sdlc_live_run`) initialized in `live_prepare`.
2. Child activity spans (`live_prepare`, `live_discuss_plan`, `live_implement`, `live_test_author`, `live_preflight`, `live_repair`, `live_test_repair`, `live_tests`, `live_review`, `live_publish`) and Epic/Backlog AI jobs (`epic_ai`, `ai`).
3. Nested `llm` child spans (`llm:<role>`) with `usage_metadata`, `ls_provider`, `ls_model_name`, and `prompt_version`.
4. Nested `tool` child spans (`sandbox:verify`, `sandbox:format`).
5. Idempotent programmatic feedback (`feedback_id = uuid5(...)`):
   - `human_plan_approved`
   - `sandbox_tests_passed`
   - `first_pass_verified`
   - `repair_cycles_used`
   - `code_review_passed`
   - `security_review_passed`
   - `pr_published`
   - `pr_merged` (updated asynchronously by the PR lifecycle observer)

## Versioned Prompt Registry & Multi-Stack Eval Platform

Role instructions are managed in `services/platform/src/sdlc_platform/live/prompts.py` with SHA-256 digests.

### Zero-Cost Dry-Run Gate (CI-safe)

```sh
uv run python scripts/run_evals.py --suite all --mode dry-run
```

### Live Local Multi-Model & Consistency Benchmark (`--mode live-local`)

Runs directly against `Model().complete(...)` without requiring `LANGSMITH_API_KEY`, computes multi-trial `pass@1` / `pass^k` consistency and Cost/Quality/Latency Pareto tables, and enforces regression gates against a saved baseline JSON:

```sh
uv run python scripts/run_evals.py \
  --suite all \
  --mode live-local \
  --models openai:gpt-4.1-mini,anthropic:claude-sonnet-4-6,gemini:gemini-2.5-pro \
  --trials 3 \
  --execute-sandbox \
  --baseline evals/reports/baseline.json \
  --json-out evals/reports/latest.json \
  --report evals/reports/latest.md
```

Local OpenAI-compatible endpoints (Ollama, vLLM, LiteLLM) are also supported:

```sh
uv run python scripts/run_evals.py \
  --suite code_review \
  --mode live-local \
  --provider openai_compatible \
  --model qwen2.5-coder:32b \
  --endpoint-id local-ollama \
  --base-url http://127.0.0.1:11434/v1 \
  --no-auth
```

### LangSmith Cloud Experiment & Prompt Hub Sync (`--mode live`)

```sh
uv run python scripts/run_evals.py \
  --suite all \
  --mode live \
  --provider openai \
  --model gpt-4.1 \
  --report evals/reports/latest.md \
  --push-prompts
```

### Included Benchmark Suites (66 Curated Multi-Stack & Adversarial Cases)
- **`security_review` (16 cases)**: SQLi (Python/EF Core/JDBC), path traversal, shell injection, secret exposure, unsafe `eval()` / Java deserialization, Angular XSS, monorepo workspace escapes, clean true negatives, and adversarial prompt-injection comments.
- **`code_review` (14 cases)**: Concurrency races, contract regressions, tautological tests, `.NET` `async void` & captive DI lifetimes, Java shared mutable static state & unguarded `Optional.get()`, Angular RxJS leaks & missing standalone imports, cross-workspace edits, and adversarial comments.
- **`planner_quality` (12 cases)**: Ambiguous destructive policies vs. clear specs across Python, Node/TS, `.NET 8`, Java 21, Angular, monorepo boundaries, and prompt-injection bypass attempts.
- **`epic_architect` (8 cases)**: Multi-wave DAG decomposition, repository file grounding, pre-mortem risks, enterprise `.NET + Angular` monorepo planning, and adversarial constraint-drop resistance.
- **`implementer_e2e` (6 cases)**: End-to-end code generation validated against path/suppression policies and offline `--network none` Docker sandboxes across Python, Node/TS, `.NET 8`, Java 21, Angular, and scoped monorepos.
- **`test_author_mutation` (5 cases)**: Mutation-catch verification requiring generated tests to fail on `(buggy_files)` and pass on `(fixed_files)` across all 5 runtime stacks.
- **`repair_loop` (5 cases)**: 1-cycle stderr diagnosis and fix verification across Ruff, `tsc`, `dotnet build`, Java/JUnit, and Angular standalone errors.

### Closed-Loop Failure Harvester (`scripts/harvest_eval_case.py`)

Exports failing production runs (`human_plan_approved=0`, `repair_cycles_used >= 2`, review failures, or published unmerged PRs) through `sdlc_platform.live.tracing.scrub` into pending human-review draft fixtures:

```sh
uv run python scripts/harvest_eval_case.py --from-json traces.json --out-dir evals/harvested
uv run python scripts/harvest_eval_case.py --project agentic-sdlc-platform --limit 50 --out-dir evals/harvested
```

### Prompt & Model Promotion Policy
1. PR CI passes `uv run python scripts/run_evals.py --suite all --mode dry-run` and `uv run pytest`.
2. Candidate prompt/model passes `--mode live-local --trials 3 --baseline evals/reports/baseline.json` with zero threshold, adversarial bypass, or baseline regressions.
3. Post-deploy LangSmith online signals (`first_pass_verified`, `pr_merged`, `repair_cycles_used`) hold steady across subsequent live runs.


## Execution evidence and unknown costs

Without `--execute-sandbox`, execution suites record `execution_verified: false` and `not_run` execution metadata. Their execution scores are zero, not passing tests. Dry-run static fixture checks have their own metric and may pass the CI fixture gate, but `promotion_ready` remains false. Live execution suites without sandbox evidence fail promotion gates. These fixture results must not be presented as model benchmark results.

Unknown pricing, invalid prices, or total tokens without an input/output split produce an unknown cost. Unknown-cost rows are excluded from cost-based Pareto ranking. Supply a reviewed pricing file for custom providers; provider bills remain authoritative.

## Compare evaluation reports locally

Run `uv run python scripts/run_evals.py --suite all --mode dry-run --json-out /tmp/evals.json` to generate an offline fixture report. In **Analytics → Compare evaluation reports**, select one or two JSON files up to 5 MiB each. The viewer reads them in the browser without uploading them or starting model calls. Clear the files or leave Analytics to discard the comparison.

The first file is the baseline. Swap it to reverse the comparison. Pass@1 estimates the success rate of a single trial, averaged across cases. The all-trials column shows the share of cases that passed every trial. Changes are in percentage points. A dash means a value is unavailable or no unique baseline row matches the suite, mode, execution flag, case IDs and trial count. Check the actual dataset and prompt revisions before attributing a difference to a model. Imported gate results are self-reported. A passing fixture gate cannot establish live model performance.

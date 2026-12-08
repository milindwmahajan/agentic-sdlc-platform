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

## Versioned Prompt Registry & Seeded-Defect Evals

Role instructions are managed in `services/platform/src/sdlc_platform/live/prompts.py` with SHA-256 digests.

### Zero-Cost Dry-Run Verification (CI-safe)

```sh
uv run python scripts/run_evals.py --suite all --mode dry-run
```

### Live Cross-Model Benchmark Experiment

```sh
uv run python scripts/run_evals.py \
  --suite all \
  --mode live \
  --provider openai \
  --model gpt-4.1 \
  --report evals/reports/latest.md
```

### Sync Versioned Prompts to LangSmith Prompt Hub

```sh
uv run python scripts/run_evals.py --suite security_review --mode dry-run --push-prompts
```

### Included Benchmark Suites (20 Curated Cases)
- **`security_review` (8 cases)**: 5 seeded vulnerabilities (SQL injection, path traversal, `subprocess(shell=True)`, credential leakage in logs, `eval()`) + 3 clean/loopback-safe negatives.
- **`code_review` (6 cases)**: 4 seeded regressions (off-by-one concurrency cap, forbidding optional `Location` header, tautological test assertion, `/health` contract break) + 2 clean Python & Node/TS implementations.
- **`planner_quality` (6 cases)**: 3 genuinely ambiguous/contradictory specs (must raise blocking `questions` with `impact` and `why_no_safe_default`) + 3 clear specs (must return `questions == []`, exact `AC-1..AC-N` mappings, and recorded `decisions`).

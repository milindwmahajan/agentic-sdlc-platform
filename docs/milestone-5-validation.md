# Milestone 5 release verification

Validated locally on 2026-12-03. No paid model or embedding calls were made for this release's verification.
The original repository had no commits; this release creates the initial complete local baseline on `main`.
No remote push is part of the release.

## Verification matrix

| Gate | Observed result |
|---|---|
| `uv run ruff check .` | Passed |
| `uv run ruff format --check .` | Passed (all discovered Python files) |
| Full `uv run pytest -q` with disposable PostgreSQL | **362 passed, zero failed, zero skipped** |
| `scripts/check_workflows.py` | 7 PASS assertion groups |
| `scripts/check_live_workflows.py` | 14 PASS assertion groups |
| `scripts/check_ticket_workflows.py` | 1 PASS group |
| `scripts/check_backlog_workflows.py` | 1 PASS group |
| `scripts/check_pr_workflows.py` | 1 PASS group |
| `scripts/check_repository_workflows.py` | 1 PASS group |
| `scripts/check_context_workflows.py` | 1 PASS group |
| Total Temporal scripts | **7 scripts; 26 PASS assertion groups** |
| `scripts/check_sandbox.py` | **3 PASS groups**, real Docker and Compose broker |
| `scripts/smoke.py` | **6 PASS groups**, deployed API and Temporal; simulation only |
| Dashboard `npm run build` | Passed TypeScript and Vite production build |
| Dashboard `npm audit` | **0 vulnerabilities** |
| Full Playwright matrix | **68 passed: 34 desktop + 34 mobile**, zero skips |
| `scripts/doctor.py` | 12/12 checks pass; host disk warning remains visible |
| Compose deployment | Six persistent services healthy; migration completed successfully |
| Git/credential audit | No credential signatures or configured secret values found in eligible files |

The backend suite reports one upstream Starlette/httpx deprecation warning; it is not a failing or skipped
test. Temporal assertion-group counts are script assertions, not pytest test counts, and are reported separately.
Playwright uses mocked APIs to exercise failure paths without paid work; live browser inspection separately
confirmed the deployed System Health view, all service statuses, schema/vector version and real host disk warning.

## Live deployment evidence

- Endpoint: `http://127.0.0.1:4180`.
- Healthy services: `api`, `dashboard`, `postgres`, `temporal`, `worker`, `live-worker`.
- PostgreSQL extension: pgvector **0.8.7**; schema migration **10**.
- API, database, Temporal, live worker, ticket watcher and sandbox report `ok`.
- Policy: **Plan Approval: Human Required; Merge Policy: Manual**.
- Host and Docker storage are reported separately. The host has approximately 4–5 GiB free at verification,
  below the 5 GiB warning threshold but above the 2 GiB blocking threshold. Capacity changes with other apps.
- The guard blocked a rebuild below 2 GiB. Reclaiming **3.431 GB of recreatable Docker build cache** restored
  space; database volumes and configured runtime images were preserved. One confirmed old exited sandbox
  container was removed. No sandbox containers remained after verification.
- Existing repository/run/backlog state survived migration. The deployed smoke test adds six labelled
  simulation runs; it does not create real PRs or model calls.

Detailed local logs are ignored under `.artifacts/diagnostics/m5-*`. They are not committed because operational
artifacts may contain repository context. The committed report and file manifest are the portable evidence summary.

## Implementation files

New module and test files:

- `services/platform/src/sdlc_platform/retrieval.py`
- `services/platform/src/sdlc_platform/embeddings.py`
- `services/platform/src/sdlc_platform/operations.py`
- `apps/dashboard/src/SystemHealth.tsx`
- `apps/dashboard/tests/operations.spec.ts`
- `tests/test_retrieval.py`
- `tests/test_operations.py`
- `scripts/doctor.py`
- `scripts/audit_secrets.py`
- `scripts/check_context_workflows.py`
- `QUICKSTART.md`
- `ARCHITECTURE.md`
- `docs/operations-and-context.md`
- `docs/milestone-5-validation.md`
- `docs/release-file-manifest.txt`

Existing integration points updated:

- `services/platform/src/sdlc_platform/storage.py`: migration 10.
- `services/platform/src/sdlc_platform/api.py`: independent operations endpoint, no repository dependency for health.
- `services/platform/src/sdlc_platform/live/activities.py`: planning/implementation/review context retrieval.
- `services/platform/src/sdlc_platform/live/task_contracts.py`: retrieval-mode approval binding.
- `services/platform/src/sdlc_platform/live/models.py`: versioned retrieval prompt configuration.
- `services/platform/src/sdlc_platform/live/providers.py`: read-only documentation selection.
- `services/platform/src/sdlc_platform/live/sandbox.py`: disk guard and failure-resilient cleanup attempts.
- `services/platform/src/sdlc_platform/live/worker.py`: sandbox/disk heartbeat data.
- `apps/dashboard/src/main.tsx`, `apps/dashboard/src/style.css`: operations navigation and responsive cards.
- `apps/dashboard/playwright.config.ts`: entire suite in desktop and mobile projects.
- `scripts/build_sandbox.py`, `scripts/update_python_runtime.py`: pre-build disk guards.
- `compose.live.yaml`: empty read-only host filesystem capacity probe for the broker.
- `deploy/live.env.example`: optional embeddings disabled by default.
- `.gitignore`, `.dockerignore`: secrets, environment files, artifacts and cache exclusions.
- `README.md`, `docs/product-workflow.md`: current product entry points and behavior.

The formatting gate also normalizes existing Python files. Because there was no prior Git commit, **every
file in the initial commit is formally added**, including previously implemented milestones. The complete,
exact committed path list is [release-file-manifest.txt](release-file-manifest.txt); it is not a fabricated
Milestone 4 diff. Use `git show --stat HEAD` and `git status --short` to inspect the local baseline.

## Reproduce safely

Use a dedicated disposable `pgvector/pgvector:pg17` database and set `TICKET_TEST_DATABASE_URL`. Do not point
these tests at the product database: integration fixtures truncate tables. Run the seven Temporal scripts
sequentially when sharing one test database. Run `check_sandbox.py` against the vetted local starter/runtime;
it uses fixed in-memory fixtures and the Compose broker without model calls.

```sh
uv run ruff check .
uv run ruff format --check .
TICKET_TEST_DATABASE_URL=postgresql://... uv run pytest -q
# With the same disposable URL, run each scripts/check_*workflows.py individually.
uv run python scripts/check_sandbox.py
uv run python scripts/smoke.py
cd apps/dashboard
npm run build
npm audit
npx playwright test
cd ../..
uv run python scripts/doctor.py
uv run python scripts/audit_secrets.py
git status --short
```

Playwright currently uses the installed macOS Google Chrome path in its configuration. On another operating
system, configure an installed browser or Playwright-managed Chromium before running browser tests.

## Readiness verdict

Ready for the next engineer to run and evaluate locally within the documented Python/runtime limits.
This is not a claim of universal repository support, defect-free generated code, production authentication,
or disaster-recovery/HA certification. No fresh paid end-to-end agent run was purchased during this release.
Optional OpenAI embeddings were validated with mocked responses, including failures, cache reuse and provider-key
separation. Human plan approval and manual GitHub merge remain mandatory for registered repositories.

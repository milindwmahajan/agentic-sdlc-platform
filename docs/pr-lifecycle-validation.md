# Milestone 3 validation — 2026-12-03

Implemented and deployed locally at http://127.0.0.1:4180. Human plan approval and manual merge remain
required. Validation made zero paid model calls and no GitHub writes.

## Verification results

- **306 backend tests passed, 0 skipped**, including 27 new reconciliation/recovery tests. Real disposable
  PostgreSQL exercised migration 8, durable observations, immutable historical evidence, concurrent
  recovery deduplication and terminal scan filtering. One existing Starlette/httpx deprecation warning.
- **28 Playwright tests passed**, including 3 new lifecycle tests: explicit recovery confirmation and
  cancellation, external-head refusal, merged commit display, merge count and mobile layout. Vite build passed.
- **5 Temporal suites passed**, with 24 reported assertion groups: simulation (7), live orchestration (14),
  ticket intake (1), backlog handoff (1), and new durable recovery dispatch (1). Model/GitHub/sandbox
  activities were deterministic fixtures. Recovery tests rejected an old approval, started with empty
  evidence, produced all 5 fresh evidence kinds, preserved manual merge and survived worker replacement.
- Ruff passed.
- A **real local bare Git remote** verified both a successful expected-head update and refusal when a
  simulated human commit lands immediately before push. The human commit remains the remote head.
- Read-only live Git transport verification fetched an existing unpublished candidate SHA from the
  configured private repository using the deployed worker's askpass authentication. No ref was written.

## Live deployment evidence

Docker Compose rebuilt the API, workers and dashboard and applied migration 8. All six long-running
services were healthy: PostgreSQL, Temporal, API, simulation worker, live worker and dashboard.
The one-shot migration service exited successfully. `/v1/health` returned `status: ok`,
`real_agents: true`, `repository_access: true`, and `merge_enabled: false`.

Background reconciliation discovered the previously invisible human merges:

| PR | Dashboard state | Merge SHA | GitHub merge timestamp |
| --- | --- | --- | --- |
| #2 | `pr_merged` | `33c9f43f35c86b5fc58cafa865c3b1d192a4c2e7` | `2026-12-03T15:43:04Z` |
| #3 | `pr_merged` | `35e1251131851f56a83da8425036929fe16b3b10` | `2026-12-03T15:31:24Z` |

The deployed browser's Refresh PR Status action was exercised for PR #3 and visibly advanced its
last-check timestamp while retaining the confirmed merge SHA/time. The final deployed dashboard
also showed **2 real merges** and **0 open work**; merge totals deduplicate recovery runs by PR URL. The database retained 47 existing
runs, with zero recovery requests created during validation. No live recovery was started: existing PRs
are already merged, and automated recovery coverage uses mocked model/GitHub adapters plus real Git lease tests.

Logs are in the local ignored `.artifacts/diagnostics/pr-*.log` files. These are execution evidence,
not a claim that arbitrary repositories or every future model-generated change are guaranteed correct.
See [PR lifecycle](pr-lifecycle.md) for supported repository boundaries and recovery retry limitations.

## Exact new files — 12

```text
services/platform/src/sdlc_platform/prs/__init__.py
services/platform/src/sdlc_platform/prs/store.py
services/platform/src/sdlc_platform/prs/service.py
services/platform/src/sdlc_platform/prs/recovery.py
services/platform/src/sdlc_platform/prs/routes.py
apps/dashboard/src/PRLifecycle.tsx
apps/dashboard/tests/pr-lifecycle.spec.ts
tests/test_pr_lifecycle.py
tests/test_pr_database.py
scripts/check_pr_workflows.py
docs/pr-lifecycle.md
docs/pr-lifecycle-validation.md
```

## Exact existing files changed — 13

```text
services/platform/src/sdlc_platform/api.py
services/platform/src/sdlc_platform/storage.py
services/platform/src/sdlc_platform/tickets/broker.py
services/platform/src/sdlc_platform/live/worker.py
services/platform/src/sdlc_platform/live/workflow.py
services/platform/src/sdlc_platform/live/activities.py
services/platform/src/sdlc_platform/live/providers.py
services/platform/src/sdlc_platform/live/task_contracts.py
services/platform/Dockerfile.live
apps/dashboard/src/main.tsx
scripts/check_live_workflows.py
README.md
docs/product-workflow.md
```

## Reproduce

Set `TICKET_TEST_DATABASE_URL` to a **disposable** PostgreSQL instance. Test fixtures truncate tables;
never point it at the application database. Run database suites sequentially:

```sh
uv run ruff check .
uv run pytest -q
uv run python scripts/check_pr_workflows.py
uv run python scripts/check_ticket_workflows.py
uv run python scripts/check_backlog_workflows.py
uv run python scripts/check_live_workflows.py
uv run python scripts/check_workflows.py
```

Run `npx playwright test` from `apps/dashboard`. Deploy with
`docker compose -f compose.yaml -f compose.live.yaml up --build -d --wait`.

# Milestone 2 — Validation and exact change manifest

Validated locally on 2026-12-03. No paid live model calls or real GitHub issue creations were
performed for this milestone. Manual authoring was exercised against the deployed application.

## Test results

- **279 backend tests passed, zero failed, zero skipped**: all 255 Milestone 1 tests plus
  24 new backlog tests. PostgreSQL tests used an isolated disposable database.
- **25 Playwright tests passed**: all 21 existing browser tests plus 4 backlog flows.
- Ruff passed; TypeScript/Vite production build passed.
- Four real Temporal development-server suites passed: simulation regression, live workflow
  regression, ticket intake recovery, and the new backlog-to-SDLC integration. External
  model/provider activities were mocked; these tests do not make paid calls.

Coverage includes draft lifecycle, readiness and question gates, immutable approved snapshots,
revision invalidation on editing, concurrent publication deduplication, conflicting publish/direct
handoffs, explicit 403 retry and direct fallback, ambiguous-write reconciliation, crashed job
handling, AI request deduplication, 1–5 draft bounds and three clarification-round limit.
The AI adapter test confirms repository/source/issues are read before invoking the planner.

The new real PostgreSQL/Temporal integration verifies that a direct approved-ticket handoff
creates one workflow, records `backlog_item_id` and `approved_revision`, stops at Awaiting Plan
Approval, and keeps manual merge. Ticket approval never becomes plan approval.

Browser flows cover manual creation/editing/re-approval/direct handoff, 403 publication fallback,
AI drafting acknowledgement and clarification, and mobile layout. Existing intake, approval,
model configuration, merge controls and workflow display tests remain passing.

## Deployed verification

Built Docker images, applied migration 7, and recreated the local services. All six persistent
services report running/healthy: API, dashboard, live-worker, simulation worker, PostgreSQL and
Temporal. The migration command completed successfully. No deployment credentials were changed.

At `http://127.0.0.1:4180`, the live API test:

1. Created a manual draft and approved revision 1.
2. Edited it to revision 2 and confirmed approval was cleared.
3. Submitted and approved revision 2, then archived the verification item.
4. Re-read the persisted archived item successfully.
5. Confirmed backlog job count stayed at zero and the existing SDLC run count did not change.
6. Confirmed health `status=ok`, `merge_enabled=false`, and merge policy `manual`.

The retained test record is titled **Milestone 2 verification — manual authoring**, revision 2,
Archived. It is harmless local audit evidence, not a development task. Real Chrome was refreshed
and the deployed Backlog workspace visibly displayed this persisted item and the manual editor.

GitHub publication success/403/timeout paths and paid AI drafting were verified with deterministic
mocks. No new live publication permission claim is made; the badge is correctly **not verified**
until a real attempt provides evidence. This module does not add enterprise authentication,
multi-tenancy or general repository onboarding to the existing local application.

Evidence is in ignored `.artifacts/diagnostics/backlog-*.log`,
`backlog-live-verification.json` and `backlog-services.json`. Secrets are not included.

## Exact files added — 12

```text
services/platform/src/sdlc_platform/backlog/__init__.py
services/platform/src/sdlc_platform/backlog/models.py
services/platform/src/sdlc_platform/backlog/store.py
services/platform/src/sdlc_platform/backlog/worker.py
services/platform/src/sdlc_platform/backlog/routes.py
apps/dashboard/src/Backlog.tsx
apps/dashboard/tests/backlog.spec.ts
tests/test_backlog.py
tests/test_backlog_database.py
scripts/check_backlog_workflows.py
docs/backlog-workspace.md
docs/backlog-validation.md
```

## Exact existing files changed — 11

```text
services/platform/src/sdlc_platform/api.py
services/platform/src/sdlc_platform/storage.py
services/platform/src/sdlc_platform/tickets/models.py
services/platform/src/sdlc_platform/tickets/providers.py
services/platform/src/sdlc_platform/tickets/broker.py
services/platform/src/sdlc_platform/live/worker.py
services/platform/src/sdlc_platform/live/workflow.py
apps/dashboard/src/main.tsx
apps/dashboard/src/style.css
README.md
docs/product-workflow.md
```

## Reproduction

Set `TICKET_TEST_DATABASE_URL` to a disposable PostgreSQL database; never use the application's
production/local persisted database because test fixtures truncate their tables. Run database
suites sequentially when sharing that disposable URL:

```sh
uv run ruff check .
uv run pytest -q
uv run python scripts/check_backlog_workflows.py
uv run python scripts/check_ticket_workflows.py
uv run python scripts/check_live_workflows.py
uv run python scripts/check_workflows.py
```

From `apps/dashboard`, run `npx playwright test`. PostgreSQL tests skip if their disposable URL
is absent; the recorded 279-test run supplied it, with no skips. All model generation and GitHub
write operations in automated tests use mocks. Local live verification only authors/approves/
archives an internal ticket and reads application state.

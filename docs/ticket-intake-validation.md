# Ticket intake milestone — validation and change manifest

Validated 2026-12-03. No paid model calls were made for this milestone.

## Tests

- **255 backend tests passed; zero failures and zero skips.** Includes the existing 208
  tests and 47 new tests for readiness, signatures, normalization, ingress, CAS configuration,
  dispatch boundaries and PostgreSQL concurrency/recovery.
- **21 Playwright browser tests passed**, including all 16 existing tests and 5 new intake tests.
- Ruff passed; TypeScript/Vite production build passed.
- `scripts/check_ticket_workflows.py` passed against real disposable PostgreSQL and a real
  Temporal development server, with fake model/provider activities. Verified read-only browse,
  webhook/poll dedup, durable dispatch, manual merge, human approval stop, ambiguous-start
  reconciliation and worker replacement without a second planning call.
- Existing `scripts/check_live_workflows.py` and `scripts/check_workflows.py` passed their
  full live-orchestration and simulation regression scenarios, using fake external activities.

The PostgreSQL suite raced 30 poll/webhook deliveries, verified exactly one intake, rejected
conflicting delivery-ID reuse, preserved newest observations, checked CAS conflicts and
lease recovery, and proved concurrent dispatch recovery freezes a single input snapshot.

The browser tests cover ready selection and exact-version start, missing AC feedback and
copyable template, empty lists and permission errors, paid-planning acknowledgement and
mobile layout, and existing-run visibility/duplicate prevention.

## Live deployment verification

Built API, migration, simulation worker, live worker and dashboard images; applied schema
migration 6; recreated services with Docker Compose. All six persistent services report
**running / healthy**: postgres, temporal, api, worker, live-worker and dashboard. The one-shot
migration service completed successfully.

At `http://127.0.0.1:4180`:

- Health: `status=ok`, `mode=hybrid`, `merge_enabled=false`.
- Merge policy: revision 0, `manual`.
- Intake policy: revision 0, `manual_only`, label `ready-for-ai`, interval 60 seconds.
- Watcher: fresh healthy heartbeat, no error, automatic polling disabled.
- Real GitHub issue picker: HTTP 200, configured repository, empty issue list.
- Signed webhook secrets: unconfigured by default; unsigned GitHub, Linear and Jira requests
  each returned HTTP 403 through the deployed nginx gateway.
- Real Chrome UI: ticket workspace opened, manual mode visible, Browse Open Issues returned
  the correct empty-state guidance. No ticket run was started.

Local logs are under ignored `.artifacts/diagnostics/intake-*.log`. Secrets were not printed
or committed. External SaaS webhook deliveries and a paid real-ticket planning run were not
performed; those require provider configuration and an actual ready ticket. This is not a
claim of live Jira/Linear API synchronization or public multi-tenant production readiness.

## Exact files added

```text
apps/dashboard/src/TicketIntake.tsx
apps/dashboard/tests/ticket-intake.spec.ts
services/platform/src/sdlc_platform/tickets/__init__.py
services/platform/src/sdlc_platform/tickets/models.py
services/platform/src/sdlc_platform/tickets/providers.py
services/platform/src/sdlc_platform/tickets/signatures.py
services/platform/src/sdlc_platform/tickets/store.py
services/platform/src/sdlc_platform/tickets/broker.py
services/platform/src/sdlc_platform/tickets/engine.py
services/platform/src/sdlc_platform/tickets/routes.py
services/platform/src/sdlc_platform/tickets/workflow.py
services/platform/src/sdlc_platform/worker_health.py
tests/test_tickets.py
tests/test_ticket_database.py
tests/test_ticket_engine.py
scripts/check_ticket_workflows.py
docs/ticket-intake.md
docs/ticket-intake-validation.md
```

## Exact existing files changed

```text
apps/dashboard/src/main.tsx
apps/dashboard/src/style.css
apps/dashboard/nginx.conf
services/platform/src/sdlc_platform/api.py
services/platform/src/sdlc_platform/storage.py
services/platform/src/sdlc_platform/live/activities.py
services/platform/src/sdlc_platform/live/providers.py
services/platform/src/sdlc_platform/live/task_contracts.py
services/platform/src/sdlc_platform/live/worker.py
services/platform/src/sdlc_platform/live/workflow.py
compose.yaml
compose.live.yaml
README.md
docs/product-workflow.md
```

## Reproducing verification

Use a disposable PostgreSQL database, never the application database: the database tests
truncate their test tables. Set `TICKET_TEST_DATABASE_URL` to that disposable database, then:

```sh
uv run ruff check .
uv run pytest -q
uv run python scripts/check_ticket_workflows.py
uv run python scripts/check_live_workflows.py
uv run python scripts/check_workflows.py
```

From `apps/dashboard`, run `npx playwright test`. The configured browser runner uses the
installed macOS Chrome executable. PostgreSQL tests skip when the disposable URL is absent;
the recorded 255-test run supplied it, so none were skipped. The temporary test database was
isolated from the deployed application's PostgreSQL volume.

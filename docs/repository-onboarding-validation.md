# Milestone 4 validation — 2026-12-03

Deployed locally at http://127.0.0.1:4180. Validation used no paid model calls and performed no GitHub
writes. The system remains manual-merge and requires human plan approval.

## Test results

- **346 backend tests passed, 0 skipped**, including **40 new tests**. Tests covered strict argv/path
  rejection, immutable protections, context scoping, capability grading, baseline gates, metadata URL
  correctness, generic-repository acceptance contracts, PostgreSQL CRUD/CAS, seed preservation, readiness
  invalidation, concurrent edits, per-repository slots, scoped backlog/intake, default-repo disablement,
  frozen dispatch profiles, and polling failure isolation.
- **31 Playwright tests passed**, including **3 new onboarding tests**. Coverage includes creating a
  draft, running preflight, selecting a ready repository, verifying scoped request headers, invalidating
  readiness on edit, save-before-preflight behavior, disablement, fixed presets and mobile capability
  matrix layout. TypeScript and Vite builds passed.
- **6 Temporal suites passed**, reporting **25 assertion groups**: simulation (7), live workflow (14),
  PR recovery (1), ticket intake (1), backlog handoff (1), and new multi-repository dispatch (1).
  The new suite ran two repositories concurrently with distinct issue identities, frozen profiles,
  separate active slots and independent human approval stops. All model/GitHub activities were fixtures.
- Ruff passed. The backend emitted one existing Starlette/httpx deprecation warning.

Full suites used a disposable PostgreSQL container, never the persisted application database. Logs are
in ignored `.artifacts/diagnostics/repositories-*.log` files. Existing and new tests all ran; database tests
were not skipped in the recorded full-suite result.

## Live deployment and browser evidence

Migration 9 applied successfully. All six long-running services were healthy: PostgreSQL, Temporal,
API, simulation worker, live worker and dashboard. The one-shot migration service exited successfully.
`/v1/health` returned `status: ok`, `real_agents: true`, `repository_access: true`, `merge_enabled: false`.

The existing pilot was automatically seeded as ready at revision 1. Browser validation exercised the
real Repo Doctor, which exposed a GitHub metadata trailing-slash integration bug. That URL was corrected,
a regression test added, and the full check rerun successfully. The final pilot profile is **ready,
revision 3**, with:

- HEAD `33c9f43f35c86b5fc58cafa865c3b1d192a4c2e7`.
- Contents, Pull Requests and Issues read capabilities verified.
- Contents/Pull Requests write explicitly unverified (no write probes).
- Optional Issues write unverified; Checks, Statuses and Administration reads unavailable.
- Layout/command policy passed; **lint passed, 58 unit tests passed, 58 regression tests passed** in the
  real offline non-root sandbox.

The browser also created `local-validation/milestone-4`, verified that inaccessible GitHub metadata
produced `preflight_failed`, and disabled the validation profile. It remains clearly named and disabled
at revision 3; it was never selected for paid execution. The existing pilot remains selected.

Database verification after migration and live validation: **47 run snapshots, 1 existing backlog item,
0 PR recovery requests, 0 ticket intake intents**. No SDLC run was created during this milestone's live
checks. Historical run evidence and backlog approvals were not rewritten. The pilot's existing intake
configuration remains in place.

The trusted Python harness was upgraded into a new immutable local image. Only the local
`LIVE_SANDBOX_IMAGE` setting in `.secrets/live.env` was changed; provider credentials were not displayed
or modified. This is a platform upgrade, not a per-repository onboarding requirement.

## Exact new files — 15

```text
services/platform/src/sdlc_platform/repositories/__init__.py
services/platform/src/sdlc_platform/repositories/models.py
services/platform/src/sdlc_platform/repositories/context.py
services/platform/src/sdlc_platform/repositories/store.py
services/platform/src/sdlc_platform/repositories/doctor.py
services/platform/src/sdlc_platform/repositories/routes.py
apps/dashboard/src/repository.ts
apps/dashboard/src/Repositories.tsx
apps/dashboard/tests/repositories.spec.ts
tests/test_repositories.py
tests/test_repository_database.py
scripts/check_repository_workflows.py
scripts/update_python_runtime.py
docs/repository-onboarding.md
docs/repository-onboarding-validation.md
```

## Exact existing source/configuration/documentation files changed — 30

```text
services/platform/src/sdlc_platform/api.py
services/platform/src/sdlc_platform/storage.py
services/platform/src/sdlc_platform/live/activities.py
services/platform/src/sdlc_platform/live/baseline.py
services/platform/src/sdlc_platform/live/policy.py
services/platform/src/sdlc_platform/live/providers.py
services/platform/src/sdlc_platform/live/sandbox.py
services/platform/src/sdlc_platform/live/workflow.py
services/platform/src/sdlc_platform/live/models.py
services/platform/src/sdlc_platform/live/task_contracts.py
services/platform/src/sdlc_platform/tickets/broker.py
services/platform/src/sdlc_platform/tickets/engine.py
services/platform/src/sdlc_platform/tickets/routes.py
services/platform/src/sdlc_platform/tickets/store.py
services/platform/src/sdlc_platform/tickets/providers.py
services/platform/src/sdlc_platform/tickets/workflow.py
services/platform/src/sdlc_platform/backlog/routes.py
services/platform/src/sdlc_platform/backlog/store.py
services/platform/src/sdlc_platform/backlog/worker.py
services/platform/src/sdlc_platform/prs/service.py
services/platform/src/sdlc_platform/prs/recovery.py
services/platform/src/sdlc_platform/prs/store.py
services/platform/Dockerfile
compose.live.yaml
deploy/sandbox/harness.py
apps/dashboard/src/main.tsx
apps/dashboard/src/style.css
apps/dashboard/nginx.conf
README.md
docs/product-workflow.md
```

Local ignored runtime setting change: `.secrets/live.env` sandbox image ID only. Generated logs/build
artifacts are excluded from the source manifest above.

## Reproduction and limits

Set `TICKET_TEST_DATABASE_URL` to a disposable PostgreSQL database. Test fixtures truncate tables;
never use the application's database. Run shared-database suites sequentially:

```sh
uv run ruff check .
uv run pytest -q
uv run python scripts/check_repository_workflows.py
uv run python scripts/check_pr_workflows.py
uv run python scripts/check_ticket_workflows.py
uv run python scripts/check_backlog_workflows.py
uv run python scripts/check_live_workflows.py
uv run python scripts/check_workflows.py
```

Run `npx playwright test` from `apps/dashboard`. Deploy with
`docker compose -f compose.yaml -f compose.live.yaml up --build -d --wait`.

No paid end-to-end run on an additional real repository was performed. Supported repositories must
already be accessible to the configured GitHub credential and compatible with the installed offline
Python dependency runtime. See [onboarding boundaries](repository-onboarding.md). This validation is not
an assertion of arbitrary-stack support, tenant authorization or guaranteed model-generated correctness.

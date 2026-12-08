# Analytics and in-board governance validation

Validated December 3, 2026. Changes are local; no remote push or paid model calls were required.

## Implemented

- Explicit active/all-repository board projection through `GET /v1/board`, including backlog readiness,
  recorded PR lifecycle and recovery links. New simulations capture their selected repository;
  legacy unassigned simulations map to the pilot. All-repository access is operator-wide, not tenant RBAC.
- Historical stopped-attempt filter, enabled by default, with an explicit hidden count and reversible
  visibility. No runs or evidence are deleted. Recent failures remain visible.
- Inline approved-ticket handoff with revision-bound paid-planning acknowledgement; inline plan review
  using the shared component and existing digest/revision/CSRF/actor gates; inline simulated review.
  Handoff spends nothing until the authorized planning run executes; no handoff was performed against
  a paid model during validation. Simulations remain visibly separate from real engineering.
- `GET /v1/analytics` and four dashboard panels: delivery, closed recorded time intervals, quality/repair,
  and model usage by role/provider/model. Inline SVG, theme tokens and tabular numerals; no new dependencies.

## Verification

| Check | Result |
| --- | --- |
| Backend full pytest with disposable PostgreSQL | 423 passed; zero skips; one upstream deprecation warning |
| Final analytics/API/PostgreSQL tests, including recovery linkage | 10 passed |
| Full desktop/mobile Playwright suite | 104 passed |
| Final mobile chart label checks | 2 passed |
| Deployed light/dark desktop/mobile plus inline simulation journey | 9 checks |
| Ruff check / formatting | Passed; 145 files formatted |
| TypeScript / Vite production build | Passed |
| System doctor | 15/15 passed |

Cases cover mode separation, active/all scope, invalid filter rejection, unauthenticated token-mode
refusal, retained evidence and SHA matching, empty/undated data, open/invalid timing intervals,
PR URL deduplication, repair/review outcomes, missing token usage, historical visibility,
plan-digest and ticket-revision confirmation invalidation, inline simulation transitions and keyboard/mobile scrolling.
Live verification follows an actual no-cost Temporal simulation with explicit plan approval, repair,
verification and review acknowledgement, all from the board drawer. It is not a real GitHub merge.
Screenshots were checked for desktop dark and mobile light; automated deployed checks cover all four
viewport/theme combinations. Logs and images remain under ignored `.artifacts/`.

## Deployment and storage

The API, simulation worker, live worker and dashboard were updated from existing cached runtime
images with source/compiled-asset overlays. No external dependency installation or new base images
were required. Existing Dockerfiles remain the normal reproducible build path. Superseded dangling
platform images and unused build cache were pruned immediately. Existing named volumes, database data,
repositories and secrets were preserved; only the task-created tmpfs test database was stopped/removed.
All six product services are healthy. Host free disk: **2.10 GiB**, above the 2 GiB gate but still
below the preferred 5 GiB threshold. This remains an operating warning, not generous disk headroom.

## Metric boundaries

Run cohorts use the first recorded event date; ticket approvals use their own approval timestamps.
Tickets, runs and unique PRs are different units, so stage counts are not conversion percentages.
The approved-ticket metric covers retained approved revisions, not an immutable full approval ledger.
Verified PRs require retained candidate-bound tests and reviews; merge counts are separately confirmed
by recorded PR state. A merge never represents a successful production deployment.

Duration averages/medians use sums of closed intervals per run and exclude open/invalid intervals.
PR waiting can include CI/integration delays. Quality is based on retained final evidence and repair
counters, not a full history of every test execution. Tokens are provider-reported; missing usage,
reserved/unconfirmed calls and currency costs remain unknown/unpriced rather than zero.
Board and analytics snapshot caps (1,000 and 10,000) explicitly warn when results are partial.

## Files added or changed

- `ARCHITECTURE.md`
- `QUICKSTART.md`
- `README.md`
- `apps/dashboard/src/Analytics.tsx`
- `apps/dashboard/src/DeliveryBoard.tsx`
- `apps/dashboard/src/main.tsx`
- `apps/dashboard/src/repository.ts`
- `apps/dashboard/src/style.css`
- `apps/dashboard/tests/analytics.spec.ts`
- `apps/dashboard/tests/delivery-board.spec.ts`
- `apps/dashboard/visual/analytics.spec.ts`
- `apps/dashboard/visual/board.spec.ts`
- `docs/analytics-and-board-validation.md`
- `docs/product-workflow.md`
- `services/platform/src/sdlc_platform/analytics.py`
- `services/platform/src/sdlc_platform/api.py`
- `services/platform/src/sdlc_platform/domain.py`
- `tests/test_analytics.py`

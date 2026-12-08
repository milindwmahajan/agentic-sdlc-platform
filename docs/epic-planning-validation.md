# Epic planning and dependency queue validation

Validated locally on December 4, 2026. No paid model requests, external ticket creation, GitHub writes,
real ticket approvals or real SDLC execution were performed during feature validation.

## Delivered behavior

- Repository-scoped PostgreSQL epic goals, clarification answers, revisions and approved snapshots.
- Separate bounded epic-planning prompt/schema using the configured planning model adapter; repository
  baseline, existing open issues and backlog provide context. Deterministic tests substitute model calls.
- Manual authoring/editing of proposals, acceptance criteria, hard dependencies, priority/order,
  duplicate notes and pre-mortem risks (failure, mitigation, verification, owner and severity).
- Human confirmation binds approval to the exact goal/proposal digest. Materialization atomically
  creates approved ticket revisions once; it does not start execution or bypass plan approval.
- Cycle/self/cross-repository dependency rejection; exact prerequisite revision must have a confirmed
  live merge. PR reconciliation observations are joined with workflow snapshots when checking merges.
- Direct handoff, publishing, normalized intake and pre-execution checks enforce blockers. Published
  GitHub issues retain their backlog identity/revision even after a later backlog edit.
- Priority/sequence CAS updates have separate audit events and do not invalidate ticket content approval.
- Run audit exports include the originating approved epic snapshot and its governance events.

## Evidence

- Backend: **444 passed, zero skipped**. One existing Starlette/httpx deprecation warning.
- Full Playwright: **112 passed**, desktop and mobile. Final focused epic recheck: **8 passed**.
- Workflow checks: **9 scripts passed** — epic, backlog, ticket intake, repository, PR recovery,
  context retrieval, live workflows, simulation workflows, and polyglot full journeys. These use
  real PostgreSQL/Temporal where applicable and mocked external models/GitHub. Polyglot journeys
  also exercise real offline Python/Node sandboxes and local/token authentication.
- Build, Ruff lint, formatting and whitespace checks passed.
- Deployed UI: **4 read-only checks passed**, light/dark at 1440px and 390px; no horizontal overflow.
  Pilot 01 displays its reconciled merged state in the execution queue.
- Local Docker Compose: all six services healthy; schema **13**; doctor **15/15**; approximately
  **7.1 GiB** physical host free space at verification.

Test database used a separately named disposable container with tmpfs storage, never the application's
persisted database. Validation logs/screenshots are ignored under `.artifacts/epic-*` and
`.artifacts/check_*-epics.log`. Existing tickets, approvals, runs and named volumes were preserved.

## Boundaries

The queue recommends work; it is not an autonomous paid scheduler. Hard dependencies are within one
repository. Historical free-text dependency descriptions require explicit review and linking. A
pre-mortem is planning evidence, not independent security certification. Shared-operator auth is unchanged;
individual roles/SSO and multi-tenant authorization are not implemented by this feature. Live model
response quality remains to be exercised through an explicitly authorized product run.

## Lifecycle cohesion follow-up — December 4, 2026

- Shared repository-scoped queue projection drives queue, backlog and board priority/dependency badges.
- Readiness-first groups, unique next-up recommendation, stopped-run attention handling, collapsed merges,
  and revision-bound explicit paid handoff are covered by deterministic tests.
- Lifecycle sidebar and six-step journey, visible manual/AI cards, unsaved local sample, actual DAG-depth
  execution waves and expandable secondary ticket fields are implemented without new dependencies.
- Pilot 01 merged evidence/revision 2 preserved. Pilot 02–05 updated from draft revision 1 to draft revision 2
  through CAS APIs; no ticket approved, no model call or run started. Queue scheduling uses separate CAS revisions.
- Backend: **446 passed**, zero skips (one existing Starlette httpx deprecation warning).
- All **9 workflow/integration scripts passed** against disposable PostgreSQL/Temporal with mocked external calls.
  Python and Node sandbox execution also passed within the polyglot journey checks.
- Browser validation and deployed screenshot results recorded after final verification below.
- Final Playwright suite: **120 passed**, desktop + mobile, zero skips, including local sample preservation,
  dependency waves, lifecycle navigation, paid handoff gating and consistent backlog/board badges.
- Fresh deployed screenshots: **12 workspace views** (Epics, Backlog, Board × light/dark × 1440/390px),
  plus **2 sample-wave views**, captured under `.artifacts/cohesion-*.png`. No page-level horizontal overflow.
  Final Backlog/Board captures verify Pilot 02 appears first after readiness-based ordering.
- Docker Compose redeployed using cached runtime layers, no new dependencies; all six services healthy.
  Final doctor **15/15**, schema **13**, physical host free space approximately **7.1 GiB**.
- Ruff lint/format, dashboard build and whitespace checks passed. Secret audit: zero findings.
  Architecture SVG/PNG assets under `docs/diagrams/` are now tracked as explicitly requested.

Changed implementation: `Epics.tsx`, new `ExecutionQueue.tsx`, `ExecutionWaves.tsx`, `TicketBadges.tsx`,
`Backlog.tsx`, `DeliveryBoard.tsx`, `main.tsx`, `style.css`; shared backend projection in
`backlog/dependencies.py`, `backlog/store.py`, `analytics.py`. Tests: `tests/test_epics.py` and
`apps/dashboard/tests/epics.spec.ts`. The explicit, resumable pilot correction script is
`scripts/configure_pilot_queue.py`; all writes use existing revision-bound APIs and governance logging.

## Progressive disclosure and architecture refresh — December 4, 2026

Epic planning and queue tabs preserve edits; story/risk editors collapse individually and reopen on
command failure. Frozen materialized stories remain expandable but read-only. Supporting backlog,
repository settings, successful evidence, earlier events and health diagnostic instructions use
expandable sections; approval, consent, failures and health statuses remain visible.

Dashboard build and full Playwright suite: **124 passed**, desktop/mobile, zero skips. Live light/dark
checks at 1440px and 390px passed with no page overflow, mutations or paid calls. Doctor: **15/15**.
The real search epic remains unapproved at revision 2. SVG and 1800×1580 PNG architecture diagrams
were updated and visually inspected. No backend behavior or schema changed in this update.

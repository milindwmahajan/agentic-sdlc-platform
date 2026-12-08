# Milestone 01 — Simulation Validation

Date: 2026-12-02
Status: Local simulation deployed and live API/restart checks passed against PostgreSQL and Temporal in Compose. Container vulnerability review and digest pinning remain open; this is not production or live-agent acceptance.

## Implemented scope

- FastAPI local simulation endpoints and validation.
- Temporal state machine and serialized, payload-bound commands.
- Explicit version-specific plan approval, requirement revision, cancellation, and simulated final review.
- Four fixture verification activities with repair and incomplete-result gates.
- Simulation-unit budget admission and deduplicated settlement.
- PostgreSQL snapshot projection and initialization; Compose configuration for PostgreSQL/pgvector and Temporal.
- React/TypeScript dashboard, mobile layout, stale-data notice, and disabled actions during outage.
- Locked Python/npm dependencies and container build definitions.

## Observed checks

| Check | Result | Limit |
|---|---|---|
| `uv run pytest -q` | 22 passed | Domain/input/API-boundary tests; does not exercise PostgreSQL |
| `uv run ruff check services tests scripts` | Passed | Static analysis of Python code |
| Temporal workflow sandbox preparation | Passed | SDK import/determinism restrictions, not all replay behavior |
| `uv run python scripts/check_workflows.py` | Passed seven scenario/recovery groups | Actual temporary Temporal server; in-memory projection activity fixture, not Compose/PostgreSQL |
| `npm run build --prefix apps/dashboard` | Passed | TypeScript and production asset build |
| npm audit | No reported vulnerabilities after upgrading Vite to 6.4.6 | npm dependency audit only; no container image security scan |
| Playwright dashboard tests | 4 passed after dashboard redesign | Approval/evidence, mobile form, outage safety, search/filter selection and stage display |
| Live browser workflow | Passed | Actual gateway/API/Temporal/PostgreSQL: create, approve, evidence, acknowledge review; no page errors |
| Desktop/mobile screenshots | Inspected | Generated from labeled fixture-backed browser test |
| `docker compose config --quiet` | Passed | Compose syntax/configuration only |
| ARM64 image manifests | Verified for selected pgvector and Temporal tags | Runtime compatibility not yet verified |
| Docker image build | Passed for API, worker, migration, and dashboard | Local ARM64 Docker Desktop |
| Compose startup / `scripts/smoke.py` | Passed all six scenario groups | Real PostgreSQL projection and Temporal 1.29.1; agents remain simulated |
| Worker and full-stack stop/start | Passed | Waiting plan, digest, revision, spend, and projection survived; resumed to reviewed |
| Real repository/model/Plane/GitHub execution | Not implemented or run | Remains a later milestone |

The seven Temporal groups cover success, regression and repair, blocking security finding, empty test collection, insufficient budget, requirement invalidation with in-flight cancellation, and worker replacement/replay without duplicate budget charge. The test server reported Temporal CLI 1.10.1 / Server 1.32.2. The Compose server is pinned to 1.29.1 and passed the live smoke and restart checks.

One test dependency emits a Starlette/httpx migration deprecation warning; it does not fail current tests. Resolve the dependency migration before treating the stack as a long-lived baseline.

## Important boundaries

- The simulation does not write unit tests for a real repository. Its unit/regression evidence is intentionally fabricated fixture output, visibly labeled simulated.
- The real automated tests listed above test the platform itself; they must not be confused with the simulated evidence shown in the dashboard.
- No human OAuth, multi-tenant authorization/RLS, real sandbox, real model usage, RAG retrieval, protected CI integration, or merge service exists yet.
- Local-only credentials and origin checks are not production authentication.
- No external PRs, merges, or deployments occurred.
- PostgreSQL migrations, pgvector 0.8.7, snapshot writes/reads, and restart persistence were runtime-validated in Compose. This is not a production database recovery test.
- Domain budget serialization is tested; organization-wide reservations and unknown real-provider billing outcomes are not implemented.
- The design-review findings are not all closed. Only the implemented scope has evidence here; all sandbox/real-merge findings remain live-execution blockers.

## Docker recovery and live verification

The initial low-space/read-only incident prevented Docker startup. Cache cleanup freed host space but did not repair the damaged BuildKit cache database. After preserving a local copy-on-write snapshot of the stopped Docker disk, the damaged cache database was retained under another name and Docker recreated it. No application volumes were removed. The chatbot services were verified and later stopped by the owner; they remain stopped.

All four application images built. Live startup exposed a gateway connectivity issue: a dashboard attached only to the internal network had no effective published host port. Added a separate `edge` network only for the dashboard and retained the backend `control` network as internal. Dashboard health now checks `/v1/health` through nginx; startup uses `--wait`.

Live API smoke groups passed: success, regression/repair, blocking security fixture, empty test collection, budget rejection, and requirement invalidation/in-flight cancellation. Duplicate-create payload checks and stale-approval rejection were included.

A run awaiting approval survived both worker replacement and a full project stop/start. Its revision, plan digest, and spend remained identical, its PostgreSQL projection remained available, and it subsequently completed to `reviewed`.

Observed running memory during smoke tests was approximately 379 MiB total across five services; this is a point-in-time local measurement, not capacity planning or a load test. Host free disk remained approximately 10 GiB after builds.

Resolved image digests observed:

- pgvector/pgvector:pg17: `sha256:b513c48566e4777cd3370451400000c78eda6a08131d68f4c31d4a76f27bd8fd`
- temporalio/auto-setup:1.29.1: `sha256:5b3502a3b685f9eff1b925af90c57c9e3dbeccbef367cc28a2a9712c63379312`

## Remaining acceptance work

- Review container image vulnerabilities and pin approved image digests. No clean container-security result is claimed.
- Complete pilot onboarding and implement the next provider/sandbox milestone before attempting real repository work.
- Production identity, tenant isolation, protected CI, real model agents, and merge authorization remain outside this simulation.

## Dashboard refinement

Redesigned the local workspace with summary cards, searchable runs, attention/closed filters, generation-specific workflow progress, budget utilization, clearer approval panels, and responsive desktop/mobile layouts. Blocked, cancelled, and expired states do not show a completed journey. Filtering leaves the selected detail available, and creating a run clears prior filters. Simulation labels and disabled live integrations remain explicit.

Production TypeScript/Vite build and four browser tests passed. Desktop and mobile screenshots were visually inspected. The rebuilt dashboard is served on the existing loopback URL.

Deployed UI verification also passed against the real Compose backend: create, plan approval, evidence, final acknowledgment, five completed stages, search filtering, and 390px mobile width, with no browser page errors.

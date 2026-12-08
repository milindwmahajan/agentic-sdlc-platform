# Local Simulation Milestone

This is a single-owner local simulation, not a connected SDLC service. It does not use real agents, repository code, Plane, GitHub, model credentials, or deployment pipelines.

## Implemented

- FastAPI APIs with validated inputs, payload-bound create/command idempotency, revision checks, and a local-origin write boundary.
- Temporal workflow for planning, explicit approval, implementation fixtures, four independent verification activities, repair, requirement revision, cancellation, and final review acknowledgment.
- PostgreSQL snapshot projection and schema initialization; pgvector enabled for the later retrieval milestone (no retrieval implemented yet).
- React dashboard showing requirement, plan, budget units, evidence, timeline, and explicit simulation labels.
- Success, regression/repair, blocking finding, empty-test, and insufficient-budget scenarios.

## Startup

From the project root:

```sh
docker compose config --quiet
docker compose up --build -d --wait
docker compose ps
```

Open http://127.0.0.1:4180. The only published application port binds to loopback. Existing unrelated Compose projects are not modified by these commands. Compose project name: `agentic-sdlc`.

Database roles/passwords in this initial Compose file are deliberately public local-simulation values. No host database ports are published. Do not expose this stack externally or use those values with real data. Proper identity, scoped secrets, RLS, and live providers are not implemented.

Services: dashboard/gateway, API, worker, one-shot migration, PostgreSQL/pgvector, and Temporal. Plane is intentionally deferred until the integration milestone. Only the dashboard also joins the non-internal `edge` network to publish its loopback port. The API, worker, PostgreSQL, and Temporal stay on `control`. Dashboard readiness checks the API through nginx. The internal Docker network is suitable for these non-executing fixtures; it does not demonstrate the future sandbox design.

To stop this project while preserving its data:

```sh
docker compose stop
```

Do not use volume removal or Docker factory reset as a routine troubleshooting step.

## Local checks

```sh
uv sync --python 3.12
uv run pytest -q
uv run ruff check services tests scripts
npm ci --prefix apps/dashboard
npm run build --prefix apps/dashboard
npm audit --prefix apps/dashboard
```

Actual Temporal workflow checks without Docker:

```sh
uv run python scripts/check_workflows.py
```

This downloads/starts a temporary Temporal development server and uses an in-memory projection fixture. It verifies workflow behavior and worker replacement, not PostgreSQL or Compose. Set `TEMPORAL_CLI` to an existing compatible Temporal CLI executable if necessary. The temporary development server's storage is test-only; the deployment design remains PostgreSQL-backed.

Running-stack API checks:

```sh
uv run python scripts/smoke.py
```

This creates labeled simulation runs and exercises success, repair, failed/empty verification, budget blocking, requirement invalidation, and in-flight cancellation. It requires the actual Compose stack to be healthy; it does not skip failed checks.

## Persistence and design differences

Temporal is the state authority; PostgreSQL is a monotonic snapshot projection. Create requests start a stable workflow ID derived from a UUID idempotency key. A lost response can be retried with the same key. No database state is written first, so the full future integration inbox/outbox is not required for this initial direct start path. Commands use Temporal updates with workflow-side payload checks and serialized access.

Dashboard uses 1.5-second snapshot polling, not SSE yet. Simulation budgets are abstract units, not dollars or provider tokens. Requirement changes require new approval. The demo caps generations/commands and expires an inactive wait after seven days; these limits are explicit simulation defaults, not organizational policy.

The simulation stops at `reviewed`, not `merged`. There is no merge endpoint. Human OAuth, organizations/RLS, repository sandboxing, a credential broker, provider integrations, real code generation, protected CI, retrieval, and production approval policies remain future work. Never represent fixture evidence as real unit or regression test execution.

## Environment incident on 2026-12-02

The first Docker build failed with a read-only filesystem inside Docker Desktop. The host had approximately 3.1 GiB free. After an explicitly approved restart, Docker could not start and reported a bbolt page assertion (`Page expected to be: 31, but self identifies as 0`).

At the user's request, removed only uv download/build cache and Chrome cache under `Library/Caches`. Available host space increased to approximately 9.2 GiB. Docker still failed after retry. No Docker image/volume/database reset or deletion was performed; existing chatbot containers were affected by Docker's outage. Project source is outside the Docker disk and intact.

Recovery must preserve Docker data. Do not delete metadata or factory-reset without a verified backup and explicit approval. Docker was subsequently recovered by preserving the damaged BuildKit cache database under another name and allowing Docker to recreate it. A local copy-on-write disk snapshot was retained. No application volumes were removed. The existing chatbot services were checked, then stopped by the owner. This project now builds and runs independently; live smoke scenarios pass.

# Agentic SDLC Platform v1.0

A local, single-owner control plane (**SDLC Studio**) for turning approved product requirements into verified GitHub pull requests.
Compatible Python (`pytest` + Ruff) and native Node/TypeScript (`node:test`) repositories run through isolated planning, development,
independent test-authoring, code-review, and security-review roles backed by durable Temporal workflows and PostgreSQL state.

**Human plan approval is required. Merge is manual.** Creating or editing a ticket never authorizes paid model work.
Automatic planning requires explicit intake opt-in, the configured label, and deterministic readiness checks.

![SDLC Studio Architecture](docs/diagrams/sdlc-studio-architecture.png)

## Why SDLC Studio?

- **Governed Epics & Queue**: Turn product goals into dependency-ordered stories, run pre-mortem risk reviews, and schedule execution waves without spending tokens until explicitly authorized.
- **Backlog & GitHub Ticket Intake**: Clarify and approve individual tickets with deterministic readiness gates before handing off to SDLC or publishing to GitHub Issues.
- **Plan Discussion & Human Approval**: Review generated implementation plans, ask questions, inspect revisions, and approve exact plan digests before code generation starts.
- **Isolated Sandboxes**: Run candidate tests and linters in non-root Docker containers with no network, no credentials, and no Docker socket access.
- **Multi-Provider Model Control**: Configure OpenAI, Anthropic (Claude), Google Gemini, or OpenAI-compatible endpoints (Ollama, OpenRouter, vLLM, Groq) per agent role; discover/register custom models in **Model configuration** and add or update keys anytime with `uv run python scripts/configure_models.py` without restarting containers or exposing keys to the browser or API.
- **Live Delivery Board, Analytics & Quick Switcher**: Track runs from backlog to manual PR merge, inspect cycle time / verification rates / token telemetry, and jump anywhere with `Cmd/Ctrl + K`.

## 3-Step Local Quickstart (Free Simulation Mode)

```sh
docker compose up --build -d --wait
```

1. Open **http://127.0.0.1:4180** in your browser.
2. Follow the built-in **Quick start guide** or click **+ New simulation** to walk through planning, verification, and human gates with zero model charges.
3. Ready for live GitHub runs? Follow [Quickstart](QUICKSTART.md) and [Repository onboarding](docs/repository-onboarding.md).

## Start here

- [Quickstart](QUICKSTART.md): prerequisites, local setup and the complete user journey.
- [Architecture](ARCHITECTURE.md): implemented components, trust boundaries and roadmap.
- [Product workflow](docs/product-workflow.md): approval, intake, execution and recovery behavior.
- [Repository onboarding](docs/repository-onboarding.md): supported Python/Node runtimes and Repo Doctor.
- [Operations and retrieval](docs/operations-and-context.md): context provenance, health and recovery.
- [Dashboard design system](docs/milestone-6-design-system.md): navigation, light/dark themes and visual validation.
- [Operator governance](ARCHITECTURE.md#operator-authentication-and-audit-exports-milestone-7): optional token sessions, actor attribution and verifiable evidence exports.
- [v1.0 verification](docs/milestone-8-validation.md): polyglot integration, exact test counts and release boundaries.
- [Milestone 7 verification](docs/milestone-7-validation.md): current security, audit and deployment evidence.
- [Earlier release verification](docs/milestone-5-validation.md): exact checks, counts and deployment evidence.
- [Contributing guide](CONTRIBUTING.md): local dev setup, checks and architectural invariants.
- [Security policy](SECURITY.md): trust boundaries, credential separation and vulnerability reporting.
- [MIT License](LICENSE): open-source licensing terms.

Open the deployed dashboard at **http://127.0.0.1:4180**. Use **Repositories** to register a compatible
repository, **Backlog** to author and approve tickets, **Ticket intake** to browse issues, and
**System health** to inspect services. No JSON edits or application rebuild are required to onboard
another repository that fits the supported runtime.

## Developer checks

```sh
uv sync --frozen
uv run ruff check .
uv run ruff format --check .
# Point this only at a disposable pgvector PostgreSQL database; tests truncate tables.
TICKET_TEST_DATABASE_URL=postgresql://... uv run pytest -q
cd apps/dashboard
npm ci
npm run build
npm audit
npx playwright test
```

Run `uv run python scripts/doctor.py` from the project root to check the deployed stack.
See the release report for all Temporal, database and sandbox integration commands.

## Scope

This is a tested local product, not an internet-facing multi-tenant service. It supports GitHub Python and native `node:test` repositories
compatible with their provisioned offline dependency images. Node syntax checking and optional `tsc --noEmit`
are distinct presets. Vitest/Jest, Next.js builds, JSX/TSX execution and arbitrary npm scripts are not supported. It does not guarantee defect-free
code. Multi-tenant authentication, Kubernetes, live Jira/Linear outbound writes, arbitrary dependency
installation, and .NET/Java execution remain future work. Do not expose the local gateway publicly.

The privileged broker controls Docker; generated code runs without network, credentials or the Docker
socket in disposable non-root containers. Read [Architecture](ARCHITECTURE.md) before changing that boundary.
Older requirements/design and milestone reports in `docs/` retain historical decisions; this README,
ARCHITECTURE and the latest validation report describe the current implementation.

Follow tickets and run attempts in the **Delivery Board**, with automatic state updates, blockers,
transition history and a clearly labelled simulation view. See the [board walkthrough](QUICKSTART.md#follow-delivery-on-the-board).

**Analytics** provides repository- and mode-filtered delivery, recorded wait times, verification/repair
outcomes and provider-reported usage. The Delivery Board now supports inline human gates and an explicit
historical-attempt filter. See [product workflow](docs/product-workflow.md#repository-scoped-board-inline-gates-and-analytics)
for metric definitions and safety boundaries.

### Epic planning and execution queue

**Epics & Queue** supports product goals → clarification → editable ticket/dependency proposals →
pre-mortem review → revision-bound human approval → idempotent approved-ticket creation.
Manual authoring is free; AI drafting uses the configured planning model only after explicit acknowledgement.
A dependency-aware priority queue explains which tickets can start. No automatic paid execution is added.
See [the product workflow](docs/product-workflow.md#product-goals-epics-and-dependency-aware-execution).

Start with **Load sample epic (no cost)** to explore a local three-ticket breakdown and execution waves.
The lifecycle sidebar and journey strip lead from goals to manual merge. Queue, backlog and board share
priority/dependency badges and operational ordering; direct queue handoff requires explicit paid consent.
See [cohesion validation](docs/epic-planning-validation.md#lifecycle-cohesion-follow-up--december-4-2026)
and the tracked [architecture diagram](docs/diagrams/sdlc-studio-architecture.svg).

Long workspaces use progressive disclosure: **Epics & Queue** separates planning from scheduling,
with compact story/risk editors and visible human gates. Supporting configuration, historical logs and
diagnostic help expand on demand. See the updated [architecture image](docs/diagrams/sdlc-studio-architecture.png).

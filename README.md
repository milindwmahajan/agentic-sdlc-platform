# Agentic SDLC Platform v1.0

A local, single-owner control plane (**SDLC Studio**) for turning approved product requirements into verified GitHub pull requests.
Compatible **Python** (`pytest` + Ruff), **Node/TypeScript** (`node:test`, `node --check` / `tsc --noEmit`), and opt-in offline enterprise stacks (**`.NET 8/9` xUnit**, **`Java 21` Maven + JUnit 5**, and **Angular** `ngc` + Vitest/Jest, including monorepo `workspace_root` scoping) run through isolated planning, development, independent test-authoring, code-review, and security-review roles backed by durable Temporal workflows and PostgreSQL state.

**Human plan approval is required by default (`manual`), with opt-in `auto_when_clear` policy for zero-question plans. Merge is always manual.** Creating or editing a ticket never authorizes paid model work.
Automatic planning requires explicit intake opt-in, the configured label, and deterministic readiness checks.

![SDLC Studio Architecture](docs/diagrams/sdlc-studio-architecture.png)

## Why SDLC Studio?

- **Grounded Epic AI Architect & Queue**: Turn product goals into repository-grounded, dependency-ordered stories (`size`, `likely_files`, open-issue deduping) with pre-mortem risks that propagate into downstream implementation prompts, offline `epic_architect` evals, and execution waves without spending tokens until explicitly authorized.
- **Backlog & GitHub Ticket Intake**: Clarify and approve individual tickets with deterministic readiness gates before handing off to SDLC or publishing to GitHub Issues.
- **Plan Discussion, Self-Repair & 1-Click Retry**: Review generated implementation plans, ask questions, and approve exact plan digests before code generation starts (`manual` default, opt-in `auto_when_clear` when zero blocking questions); bounded `live_repair` handles failing sandbox checks and 1 bounded non-security `code_review` repair cycle before failing closed, with 1-click pre-PR retry preserving approved ticket revisions.
- **Isolated Multi-Stack Sandboxes**: Run candidate tests and linters in non-root Docker containers with no network, no credentials, and no Docker socket access across Python, Node/TypeScript, `.NET 8/9`, `Java 21 + Maven`, and `Angular` (with monorepo `workspace_root` scoping).
- **Multi-Provider Model Control**: Configure OpenAI, Anthropic (Claude), Google Gemini (with native `responseSchema` enforcement), or OpenAI-compatible endpoints (Ollama, OpenRouter, vLLM, Groq) per agent role with role-fitness guidance; discover/register custom models in **Model configuration** and update keys anytime via `uv run python scripts/configure_models.py` without restarting containers or exposing keys to the browser or API.
- **Observability, Evals & Quality Gates**: Evaluates prompts through deterministic offline eval suites (`security_review`, `code_review`, `planner_quality`, `epic_architect` via `scripts/run_evals.py`), emits scrubbed LangSmith hierarchical traces + outcome feedback signals ([observability guide](docs/langsmith-observability-and-evals.md), [eval roadmap](docs/eval-roadmap.md)), enforces 100% Python statement coverage (`--cov-fail-under=100`), Playwright desktop/mobile + WCAG AA contrast tests, and automated secret auditing (`scripts/audit_secrets.py`).
- **Live Delivery Board, Analytics & Quick Switcher**: Track runs (and pending epics) from backlog to manual PR merge with color-coded semantic sticky-note cards, inspect cycle time / verification rates / token telemetry, and jump anywhere with `Cmd/Ctrl + K`.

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
- [Repository onboarding](docs/repository-onboarding.md): supported Python, Node/TypeScript, .NET, Java, Angular runtimes and Repo Doctor.
- [Enterprise stacks roadmap](docs/enterprise-stacks-roadmap.md): stack adapters, monorepo scoping, and conformance contracts.
- [LangSmith observability and evals](docs/langsmith-observability-and-evals.md): scrubbed tracing, online feedback, and offline eval suites (plus [eval roadmap](docs/eval-roadmap.md)).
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

This is a tested single-owner control plane, not an internet-facing multi-tenant SaaS. It supports GitHub Python, Node/TypeScript, and opt-in offline `.NET 8/9`, `Java 21 + Maven`, and `Angular` repositories (plus monorepo `workspace_root` scoping) compatible with their provisioned offline dependency images (`docs/enterprise-stacks-roadmap.md`).
It does not guarantee defect-free code. Multi-tenant RBAC/OIDC SSO, Kubernetes deployment, live Jira/Linear outbound writes, and arbitrary runtime dependency installation remain future work. Do not expose the local gateway publicly without HTTPS and operator authentication (`SDLC_AUTH_MODE=token`).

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

**Epics & Queue** supports one-step goal creation & grounded AI planning → clarification → editable ticket/size/`likely_files`/dependency proposals → pre-mortem risk review → revision-bound human approval → idempotent approved-ticket creation (with downstream `epic_risks` propagation into live implementation context). Manual authoring is free; AI drafting uses the configured planning model only after explicit acknowledgement, and pending unmaterialized epics also surface directly in the Execution queue and Delivery Board.
See [the product workflow](docs/product-workflow.md#product-goals-epics-and-dependency-aware-execution).

Start with **Load sample epic (no cost)** to explore a local three-ticket breakdown and execution waves.
The lifecycle sidebar and journey strip lead from goals to manual merge. Queue, backlog and board share
priority/dependency badges and operational ordering; direct queue handoff requires explicit paid consent.
See [cohesion validation](docs/epic-planning-validation.md#lifecycle-cohesion-follow-up--december-4-2026)
and the tracked [architecture diagram](docs/diagrams/sdlc-studio-architecture.svg).

Long workspaces use progressive disclosure: **Epics & Queue** separates planning from scheduling,
with compact story/risk editors and visible human gates. Supporting configuration, historical logs and
diagnostic help expand on demand. See the updated [architecture image](docs/diagrams/sdlc-studio-architecture.png).

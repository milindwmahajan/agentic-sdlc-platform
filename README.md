# Agentic SDLC Platform v1.0

A local, single-owner control plane (**SDLC Studio**) for turning approved product requirements into verified GitHub pull requests.
Compatible **Python** (`pytest` + Ruff), **Node/TypeScript** (`node:test`, `node --check` / `tsc --noEmit`), and opt-in offline enterprise stacks (**`.NET 8/9` xUnit**, **`Java 21` Maven + JUnit 5**, and **Angular** `ngc` + Vitest/Jest, including monorepo `workspace_root` scoping) run through isolated planning, development, independent test-authoring, code-review, and security-review roles backed by durable Temporal workflows and PostgreSQL state.

**Human plan approval is required by default (`manual`), with opt-in `auto_when_clear` policy for zero-question plans. Merge is always manual.** Creating or editing a ticket never authorizes paid model work.
Automatic planning requires explicit intake opt-in, the configured label, and deterministic readiness checks.

| Verification Pillar | Measured Baseline |
|---|---|
| **Backend & Workflow Suite** | [CI summaries](https://github.com/milindwmahajan/agentic-sdlc-platform/actions/workflows/ci.yml) report per-build pytest counts and the 100% statement coverage gate. |
| **UI & Accessibility** | The same run reports Playwright desktop and mobile results, including skips. Missing results are unknown. |
| **AI Eval Platform (7 Suites)** | `66` multi-stack & adversarial cases (static fixture gates pass; dry-run does not verify generated-code execution or model capability) |
| **Security & Repo Hygiene** | `--network none` non-root Docker sandboxes, `0` secret findings in the working-tree scan |

![SDLC Studio Architecture](docs/diagrams/sdlc-studio-architecture.png)

See the [changelog and local release checks](CHANGELOG.md).

## Visual Tour

### Live Delivery Board & Inline PR Evidence
Track every ticket and run attempt across 8 delivery stages with compact/full-board modes, capped completed-run views, and an interactive PR evidence & transition timeline drawer (`PR #N`, local verification check counts, head/base SHAs, and bounded recovery controls).

| Delivery Board | PR Verification & Evidence Drawer |
|---|---|
| ![Delivery Board](docs/screenshots/delivery-board.png) | ![PR Evidence Drawer](docs/screenshots/pr-evidence.png) |

### Executive Analytics v2 & Grounded Epic Planning
Monitor delivery funnels, 4-stage P50/P90 cycle & human-wait timing, verification failure taxonomies, and per-role token economics — alongside repository-grounded Epic AI decomposition, dependency waves, and pre-mortem risk propagation.

| Executive Analytics v2 | Epics & Execution Queue |
|---|---|
| ![Executive Analytics v2](docs/screenshots/analytics-v2.png) | ![Epics & Queue](docs/screenshots/epics-queue.png) |

## Why SDLC Studio?

- **Product Owner workspace**: Group epics into cross-repository projects, expand their stories and dependencies, resolve decisions, and explicitly accept, cancel or reopen epic outcomes. Closure records success-criteria acceptance and unfinished-story deferrals without changing ticket/plan approvals. See [the workflow](docs/product-workflow.md#product-owner-workspace--project-visibility-and-epic-acceptance).

- **Grounded Epic AI Architect & Queue**: Turn product goals into repository-grounded, dependency-ordered stories (`size`, `likely_files`, open-issue deduping) with pre-mortem risks that propagate into downstream implementation prompts, offline `epic_architect` evals, and execution waves without spending tokens until explicitly authorized.
- **Backlog & GitHub Ticket Intake**: Clarify and approve individual tickets with deterministic readiness gates before handing off to SDLC or publishing to GitHub Issues.
- **Plan Discussion, Self-Repair & 1-Click Retry**: Review generated implementation plans, ask questions, and approve exact plan digests before code generation starts (`manual` default, opt-in `auto_when_clear` when zero blocking questions); bounded `live_repair` handles failing sandbox checks and 1 bounded non-security `code_review` repair cycle before failing closed, with 1-click pre-PR retry preserving approved ticket revisions.
- **Isolated Multi-Stack Sandboxes**: Run candidate tests and linters in non-root Docker containers with no network, no credentials, and no Docker socket access across Python, Node/TypeScript, `.NET 8/9`, `Java 21 + Maven`, and `Angular` (with monorepo `workspace_root` scoping).
- **Multi-Provider Model Control**: Configure OpenAI, Anthropic (Claude), Google Gemini (with native `responseSchema` enforcement), or OpenAI-compatible endpoints (Ollama, vLLM, OpenRouter, LiteLLM) per agent role; discover/register custom models in **Model configuration** and update keys anytime via `uv run python scripts/configure_models.py` without restarting containers or exposing keys to the browser or API.
- **7-Suite Multi-Stack Eval Platform & Closed-Loop Flywheel**: Benchmark `security_review`, `code_review`, `planner_quality`, `epic_architect`, `implementer_e2e`, `test_author_mutation`, and `repair_loop` (`66` curated Python, Node/TS, `.NET 8`, Java 21, Angular, monorepo, and prompt-injection cases) with `--mode dry-run` CI gates, `--mode live-local` multi-trial `pass@1` / `pass^k`, baseline regression gating, Cost/Quality/Latency Pareto tables, scrubbed LangSmith hierarchical traces, and a closed-loop failure harvester (`scripts/harvest_eval_case.py`).
- **Executive Analytics v2 & Quick Switcher**: Track delivery throughput, 4-stage P50/P90 cycle/human-wait times, failure root-cause taxonomy, provider-reported token/USD economics, model scorecards, CSV/JSON report exports, and instant workspace navigation (`Cmd/Ctrl + K`).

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
- [Stability review and verification](docs/product-stability-review.md): dispatch recovery, evidence honesty, pagination and security fixes.
- [Product workflow](docs/product-workflow.md): approval, intake, execution and recovery behavior.
- [Repository onboarding](docs/repository-onboarding.md): supported Python, Node/TypeScript, .NET, Java, Angular runtimes and Repo Doctor.
- [Enterprise stacks roadmap](docs/enterprise-stacks-roadmap.md): stack adapters, monorepo scoping, and conformance contracts.
- [LangSmith observability and evals](docs/langsmith-observability-and-evals.md): scrubbed tracing, online feedback, 66-case eval suites, Pareto reporting, and failure harvesting ([eval roadmap](docs/eval-roadmap.md)).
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
uv run python scripts/audit_secrets.py
uv run ruff check .
uv run ruff format --check .
uv run python scripts/run_evals.py --suite all --mode dry-run

# Point this only at a disposable pgvector PostgreSQL database; tests truncate tables.
TICKET_TEST_DATABASE_URL=postgresql://... uv run pytest --cov=sdlc_platform --cov-report=term-missing:skip-covered --cov-fail-under=100 -q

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

**Analytics** provides repository- and mode-filtered delivery throughput, recorded 4-stage wait times,
verification/repair failure taxonomies, and provider-reported token/cost economics. The Delivery Board supports inline human gates, completed-run capping, and historical-attempt filtering. See [product workflow](docs/product-workflow.md#repository-scoped-board-inline-gates-and-analytics)
for metric definitions and safety boundaries.

### Epic planning and execution queue

**Manually merged tickets** can be linked from Runs → Already merged on GitHub? Link the PR. Select the approved, stopped live run. Include its single BL-xxxxxxxx ticket identifier in the PR description. Check the delivered scope against the approved revision, enter the PR number and full head commit SHA, then confirm. Studio verifies the repository, target branch, head and merge ancestry on GitHub. It records a delivery event and blocks duplicate retries. The original automation result stays in the audit bundle. Epic acceptance remains a separate decision.

**FastAPI test isolation** uses a preflight check for direct monkeypatch and patch.object calls on app.state in new test_*.py files. Save the original store, install a fresh one, and restore it in a finally block. If the affected fixture belongs to the independent tests, Studio pauses for review to protect those tests.

**Inconclusive reviews** can pause new live workflows for up to 24 hours. Open the affected run from the Delivery Board to confirm the displayed number of paid calls or cancel. Studio holds the repository slot while waiting. One retry is available when the remaining budget covers the missing reviews, the commit matches, and neither reviewer reported a blocking finding. The retry keeps the original plan, implementation, tests, and successful review. Publication still requires both approvals. The audit bundle includes earlier inconclusive results and the authorization. Closed runs cannot resume this way.

**Cost estimates** use the local price catalog. When OpenAI reports cache writes without their duration, the run shows a range using short and long retention rates. This range only covers recorded usage. Unconfirmed calls can add charges. Anthropic review responses rejected during parsing retain their reported token counts.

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

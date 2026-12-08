# Implementation Plan

Date: 2026-12-02
Status: Proposed delivery sequence derived from [requirements](requirements.md) and [technical design](technical-design.md).

Progress 2026-12-02: the Compose simulation is running and Docker recovery is complete. The dedicated Python starter is merged. A bounded live ticket-to-PR slice and OpenAI/Anthropic adapters are implemented; see [live pilot](live-pilot.md). A real product-created PR and GitHub CI have been demonstrated; plan discussion is also live-tested. See [project-audit.md](project-audit.md) for current evidence and remaining gates. This does not complete every enterprise milestone below.

## Milestone 0 — Bootstrap and integration feasibility

- Scaffold the proposed Python services, TypeScript dashboard, contracts, and platform tests.
- Pin compatible dependencies and ARM64-capable images; record a lock/version manifest.
- Create Compose projects for the platform and a supported Plane CE distribution, with loopback exposure, health checks, named volumes, and ignored secret files.
- Validate PostgreSQL platform/Temporal database separation and Temporal startup/migrations.
- Measure full-stack memory/CPU use against current Docker allocation; document resource adjustments rather than changing desktop settings silently.
- Confirm Plane CE ticket read/update and event authentication capabilities on the selected version.
- Confirm GitHub app permissions, review policy, required-check sources, expected-head merge and pipeline-trigger behavior in a disposable repository.
- Use GitHub reconciliation polling for loopback-only deployment; test webhook reachability only through an explicitly configured restricted ingress.
- Verify `sdlc_platform` imports do not shadow Python's standard-library `platform` module.

Exit: repeatable local startup and a written integration matrix. Missing provider credentials block live integration tests, not offline development. Do not label fake-adapter success as integration success.

## Milestone 1 — Durable control plane

- Schema/migrations, identity and repository permissions, versioned snapshots/profiles.
- API command validation, inbox/outbox, idempotency, workflow state machine and generation rules.
- Dashboard run list/detail, durable timeline/SSE reconnection, clarification and plan decisions.
- Fake ticket/GitHub/model adapters for deterministic workflow tests.
- Command-result tracking, payload-bound idempotency, stale-projection rejection, and fenced outbox delivery.

Exit: demonstrate duplicate delivery, restart recovery, requirement supersession, stale approval rejection, authorization failures, and cancellation races without live model calls.

## Milestone 2 — Isolated execution and evidence

- Fixed sandbox-controller templates and disposable tracked-source checkouts.
- Scoped tool/model gateway; no agent access to control credentials, Docker socket, host directories, or production secrets.
- Restricted network access, resource deadlines, orphan cleanup, artifact capture and integrity.
- Trusted verification publisher outside candidate execution processes.
- Agent controller/command-process separation, attempt-scoped capability revocation, path/archive validation, and empty/fabricated test-report rejection.

Exit: negative tests demonstrate blocked credential/host/network access. A malicious fixture cannot forge a trusted pass. Current local container isolation limitations are documented. Failure blocks live agent onboarding.

## Milestone 3 — Agent workflow and retrieval

- Bounded planner, implementer, code reviewer, security reviewer, and tester graphs.
- Structured outputs, input/version provenance, model configuration recording, usage reservations and limits.
- Exact source search plus authorized versioned document retrieval using PostgreSQL/pgvector.
- Required unit/regression suites and criterion-evidence mapping.
- Three-cycle default repair loop, human finding adjudication, and budget exhaustion behavior.
- Atomic budget reservations under parallel calls, retained reservations for unknown outcomes, and prevention of duplicate sandbox execution after timeout.

Exit: seeded defects are detected in a controlled evaluation; inaccurate or inconclusive reviews block rather than silently pass. Report observed quality and cost, not an invented target achievement.

## Milestone 4 — Human-authorized merge

- GitHub PR publication and authorized human review observation.
- Explicit final merge authorization bound to candidate/evidence digest.
- Restricted merge service with expected-head checks, required branch protections, unknown-result reconciliation, and serialized operations.
- Ticket updates and external pipeline observation; no deployment control.
- Queued-merge invalidation/cancellation tests and independently retried post-merge ticket synchronization.

Exit: stale head, changed requirement, revoked permissions, missing checks, cancellation, and lost merge response tests pass. A real authorized merge triggers the sandbox repository's existing pipeline as expected.

## Milestone 5 — Pilot validation

- Onboard candidates from [pilot-repositories.md](pilot-repositories.md).
- Establish credential-free passing baselines; approve concrete pilot requirements and non-production merge targets.
- Demonstrate full run on the TypeScript and Python profiles, including a repair cycle and recovery case.
- Record human review time, test evidence, observed failures, retrieval quality, and cost per accepted change.
- Test metadata/artifact restore and cleanup procedures.

Exit: requirements acceptance matrix has evidence links and explicit unresolved limitations. POC success does not imply readiness for arbitrary external repositories or public hostile multi-tenancy.

## Immediate next implementation work

The first live PR demonstration is complete. Next, prioritize dispatch reconciliation and restore validation, then configurable repository onboarding and a second pilot. Plane and human-authorized platform merge remain separate milestones. Keep public signup and automatic merging disabled.

## Inputs needed before live pilot operation

| Input | Why needed | Blocks |
|---|---|---|
| GitHub App/OAuth setup and installation | User identity and scoped repository actions | Real login/PR/merge |
| Designated non-production remote and target branch | Avoid demo changes activating production delivery | Remote pilot run |
| Plane CE instance/workspace/project and credential | Real requirement intake | Ticket integration |
| Model provider/model and data-policy choice | Source-code disclosure and cost controls | Real model execution |
| Approved execution/spend limits | Bound resource use | Real execution |
| Approved repository profile and passing baseline | Reproducible verification | Repository eligibility |

Do not ask users to paste secrets into chat. Provision them through ignored local files or the chosen secret mechanism. These inputs do not block schema, workflow, dashboard, and fake-adapter development.

## Change control

Update requirements when product scope changes; update design when implementation decisions change. Record validation separately from intended behavior. The initial design/documentation step created no application code or Compose manifests; the subsequent simulation milestone now includes both. External repositories and live agent runs remain untouched.

The [pre-implementation review](design-review.md) is a required implementation checklist. Design corrections are not verified runtime fixes; close each finding only with its specified test evidence.

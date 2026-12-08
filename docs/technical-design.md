# Technical Design — Local POC

Date: 2026-12-02
Status: Architecture baseline for implementation; integration spikes remain explicit gates.
Product contract: [requirements.md](requirements.md)

Implementation reconciliation: [project-audit.md](project-audit.md) identifies which proposed components exist, which differ in the bounded pilot, and which remain unimplemented.

## 1. Decisions

- Docker Compose is the deployment target for the local POC. Do not require Kubernetes, Helm, Kafka, or a separate vector service.
- Use a modular Python backend deployed with separate API, orchestration-worker, credential-broker, merge-service, and sandbox-controller processes where trust boundaries require separation.
- Use a React/TypeScript dashboard built with Vite and served by a small static web container. FastAPI provides application APIs; a same-origin gateway avoids unnecessary cross-origin authentication complexity.
- Use Temporal's Python SDK for the durable run lifecycle. LangGraph runs bounded agent steps inside disposable worker environments, not a second system for human approvals or run status.
- Use PostgreSQL with pgvector for platform records and retrieval. SQLAlchemy/Alembic and Pydantic are implementation choices. Pin mutually compatible versions during the bootstrap spike; do not use floating production image tags.
- Plane Community Edition is the external ticket provider. Keep its data and credentials separate from platform tables.
- V1 merge is performed by a restricted service after explicit human authorization and GitHub enforcement. No deployment orchestration.
- Local POC supports owner-controlled repositories. Container-only isolation on a shared Docker host is not sufficient to claim hostile multi-tenant execution isolation for a public service.

## 2. Component layout

```mermaid
flowchart TB
    User[Browser] --> Gateway[Same-origin gateway]
    Gateway --> Web[React dashboard]
    Gateway --> API[FastAPI and session authorization]
    Plane[Plane CE] --> Inbox[Authenticated event intake]
    GitHub[GitHub] --> Inbox
    Inbox --> DB[(Platform PostgreSQL + pgvector)]
    API --> DB
    DB --> Dispatch[Transactional outbox dispatcher]
    Dispatch --> Temporal[Temporal service]
    Temporal --> Worker[Orchestration activities]
    Worker --> Controller[Restricted sandbox controller]
    Controller --> Agents[Disposable agent and test containers]
    Agents --> Tools[Scoped tool and model gateway]
    Tools --> Context[Authorized context retrieval]
    Context --> DB
    Tools --> Broker[Repository integration broker]
    Broker --> GitHub
    Worker --> Evidence[Evidence service and artifact storage]
    Evidence --> DB
    Worker --> Merge[Restricted merge service]
    Merge --> GitHub
    Temporal --> TDB[(Temporal persistence and visibility)]
```

Arrows show logical requests, not unrestricted network connectivity. Agent containers cannot reach control databases, Temporal, Plane internals, or privileged merge endpoints.

### Responsibilities

| Component | Owns | Must not own |
|---|---|---|
| API | User sessions, permission checks, command validation, read endpoints | Agent shell execution or direct workflow-state mutation |
| Temporal workflow | Transition ordering, waits, budgets, generation counters, cancellation | Network/model calls in deterministic workflow code |
| Activity worker | Idempotent integration and sandbox operations | Unrestricted execution of repository code in its own process |
| Sandbox controller | Fixed container templates, resource limits, lifecycle | Arbitrary caller-supplied mounts, privileged flags, or host commands |
| Tool gateway | Short-lived run capabilities, model calls, scoped actions | Arbitrary credential forwarding |
| Context service | Versioned/authorized search | Unfiltered global retrieval |
| Evidence service | Trusted capture, manifests, artifact integrity | Taking agent-written success messages as passing CI |
| Merge service | Freshness validation and authorized merge | Plan generation, implementation, or branch-protection bypass |

## 3. Proposed code layout

```text
apps/dashboard/
services/platform/src/sdlc_platform/{api,auth,domain,persistence,integrations,context,evidence}/
services/workflows/src/workflows/
services/agents/src/agents/{planner,implementer,reviewer,security,tester}/
services/sandbox-controller/
services/merge-service/
contracts/
deploy/compose/
tests/{unit,integration,workflow,security,e2e,fixtures}/
docs/
```

Share typed contracts and domain validation, not credentials or mutable runtime state. This is a proposed layout, not directories implemented in this step.

Use `sdlc_platform` as the Python package name: `platform` would shadow Python's standard-library module and can break dependencies that import it. Include an import-resolution smoke test in bootstrap.

## 4. Docker Compose topology

### Platform stack

- Gateway/static dashboard, API, outbox/reconciliation process, Temporal worker.
- Temporal server and optional local Temporal UI.
- PostgreSQL with separate databases/roles for `platform`, `temporal`, and `temporal_visibility`; pgvector is enabled only where needed.
- Context/tool gateway, evidence service, repository broker, merge service, sandbox controller.
- Local artifact volume behind the evidence service; an object-store adapter can replace this later.

Plane runs its supported Community stack as a separate Compose project, connected through its API. Follow the selected release's dependencies, including Redis/Valkey, RabbitMQ, and object storage where required. Do not share Plane's application schema or silently remove required upstream services.

Networks: public gateway, control services, data, Plane internals, and per-run execution networks. Publish only gateway/UI endpoints to loopback for local development. Keep databases and internal control ports unexposed to the host unless a temporary diagnostic profile is explicitly enabled.

GitHub cannot deliver webhooks to localhost. The default local POC therefore uses authenticated, rate-limited reconciliation polling for GitHub, with freshness checks before approval and merge. Plane can deliver events over an explicitly connected internal network. Optional GitHub webhook testing requires a separately configured HTTPS ingress/tunnel exposing only the signature-validated webhook route, not the dashboard, Temporal UI, databases, or Docker API. Do not treat a webhook configuration as healthy until an end-to-end delivery is observed. Configure the human OAuth callback independently and verify it against the selected local URL.

Use named volumes, health checks, restart policies, and a migration job. Applications must retry dependency startup; `depends_on` alone is not readiness. A successful migration is required before serving writes. Back up metadata and artifacts consistently and test restore.

Compose configuration stores references to secrets, not credentials. Provision ignored secret files using Docker secrets/file mounts for the local POC. Do not mount developer home directories or repository `.env` files into workers. `.env.example` contains names and dummy values only.

### Sandbox execution

The controller starts fresh containers from approved, pinned images. Containers run non-root, drop capabilities, use no-new-privileges, have CPU/memory/PID/time limits, a read-only root filesystem, a writable task workspace, and no host mounts or Docker socket. Copy tracked source at an exact SHA through the broker; do not copy the developer working directory or ignored files.

Only the controller may access a dedicated execution daemon/endpoint. Docker API access is privileged: never expose it to API handlers or agents. For a local single-owner POC, a tightly constrained controller against Docker Desktop is a documented residual trust risk; public/multi-tenant use requires a stronger VM/microVM or equivalent boundary.

Default-deny execution egress must be implemented and tested. An internal Docker network plus an authenticated scoped proxy/tool gateway is the initial design. Do not treat DNS configuration or application instructions as a firewall. Prove that direct network access cannot bypass the gateway before live execution.

Separate dependency installation and execution where practical: approved registry access during install, no unnecessary external access during tests. Lifecycle scripts are untrusted execution too. Do not inject model-provider keys into repository-test processes; use the model gateway with bounded capabilities.

Do not place the model/agent controller and arbitrary repository commands in the same security context. Run the trusted agent loop separately from the command/test sandbox; expose file/command operations through an attempt-scoped execution API. Repository processes receive no tool-gateway capability or provider credential. Capabilities bind organization, repository, run, generation, attempt, allowed action, and expiration; the gateway rechecks revocation and active generation on every call.

The execution API canonicalizes paths, rejects traversal and escapes through symlinks, and bounds archives, files, logs, and runtime output. Disable automatic submodule/LFS fetch and Git hooks by default; explicitly approve their requirements during onboarding. Validate broker destinations against configured repository identities, not agent-provided URLs. Network gateways must restrict destinations and redirects, including private/control-plane and metadata endpoints, to avoid becoming an SSRF proxy.

### Local machine evidence

Observed 2026-12-02: Docker Desktop server 29.10.1, ARM64, 10 CPUs exposed, approximately 7.75 GiB memory allocated. `kubectl` exists but no context is configured; `kind` and `helm` were not found on PATH. No cluster or service was created.

Validate ARM64 manifests for all pinned images. The complete Plane/Temporal/platform stack plus concurrent builds may exceed the current memory allocation. Measure idle and peak use during bootstrap; start with one active execution and sequential verification if required. Parallelizable does not mean mandatory concurrent execution. Do not change Docker Desktop memory settings automatically or claim capacity before measurement.

Kubernetes is deferred. Keep runtime configuration, probes, secrets, and storage interfaces portable so deployment packaging can change without rewriting business logic.

## 5. Authentication and identities

Use GitHub OAuth login for human identity, with an explicit owner allowlist for the local pilot. Map the provider's stable user ID to organization/repository membership. Use server-side opaque sessions with Secure/HttpOnly/SameSite cookies under HTTPS, CSRF protection, session expiration, and audit events. Local HTTP-only development mode must be loopback-only and clearly disabled in external deployments.

GitHub App identities are distinct from human OAuth identity. Use separate credential boundaries for repository writes and merges. GitHub contents-write capability is broader than a branch-only capability: a scoped broker and repository rules must enforce branch/path restrictions. Never assume token scope alone prevents merges.

Plan approval occurs in the dashboard. Final GitHub review occurs in GitHub; the dashboard waits for an authorized approving review and then asks for explicit merge authorization for the current candidate. The same human may fill both roles under recorded pilot policy. Repository required-review settings remain authoritative.

GitHub App minimum permissions to validate: repository metadata read, contents write for branch/merge brokers, pull requests write for PR creation/merge operations, checks write only for the trusted evidence publisher, actions/checks/status read for observation. Do not request administration, secrets, workflow-write, or deployment-write permissions by default. Installation permissions must be validated against the selected API endpoints and split across app identities where practical.

## 6. Persistence model and invariants

All organization-owned tables include `organization_id`; composite foreign keys and permission checks prevent cross-organization references. PostgreSQL row-level security is defense in depth using non-owner/non-bypass application roles and transaction-scoped organization context. Test connection-pool reuse and error paths for context leakage.

| Table group | Essential fields / invariants |
|---|---|
| organizations, users, memberships, repository_grants | Stable identities, roles, access revocation |
| integrations, repositories | Provider IDs, installation references, encrypted credential references; no secrets in display payloads |
| repository_profiles, profile_validations | Immutable profile version/digest, approved commands, baseline SHA, validation evidence |
| work_items, requirement_snapshots, criteria | Provider revision/content digest, material-content digest, stable criterion IDs |
| runs | Workflow ID, initiator, snapshot/profile references, lifecycle projection, generation, limits |
| plans, approvals | Immutable versions, approval scope, actor, referenced digests, revocation/supersession |
| candidates, verification_attempts | Base/head SHA, generation, suite manifest, policy and environment digest |
| findings, criterion_evidence, test_results | Source and version references, severity, pass/fail/inconclusive, adjudication |
| artifacts | Content digest, owner, media type, size, retention, storage key |
| inbox_events, commands, outbox_events | Provider delivery IDs, idempotency keys, delivery state |
| run_events | Monotonic sequence per run, unique event ID, structured payload |
| external_operations | Logical action key, request digest, attempt, remote object ID, unknown-outcome state |
| usage_reservations, usage_records | Reservation, estimated maximum, actual usage, provider pricing/config version |
| document_sources, chunks, embeddings | Authorized source revision, content digest, embedding model/version/dimension |

One active logical run per organization/ticket/repository in the POC, enforced by a partial unique constraint. A new requirement generation supersedes old work within the workflow or starts an explicitly linked replacement. Never allow two generations to merge concurrently.

Large payloads live in artifact storage; Temporal history contains identifiers/digests, not source trees or full logs. Avoid treating the dashboard run projection as a second lifecycle authority.

## 7. Durable command and event flow

1. API authenticates caller, checks access and expected version, and stores command plus outbox record in one transaction.
2. Dispatcher starts/signals the stable workflow ID; retrying delivery must not start a duplicate run.
3. Workflow processes command IDs idempotently and owns generation/transition order.
4. Activities persist evidence/events with unique logical IDs. Projection delivery retries are safe.
5. Dashboard reads PostgreSQL projections and streams authorized events through server-sent events (SSE). `Last-Event-ID` permits reconnection; a snapshot endpoint repairs a cursor gap.

Webhooks are authenticated using provider-supported mechanisms, size-limited, deduplicated, stored, then acknowledged promptly. Confirm the exact Plane version's authentication semantics in the adapter spike; do not pretend an unverified signature scheme is supported. If unavailable, restrict ingress and fetch authoritative provider state before any consequential transition.

Reconciliation polls current ticket/PR/check state with rate limits. Provider events are hints, not ordered authoritative state changes. An unauthenticated event cannot authorize work.

Each workflow transition validates allowed source state and generation. Events from cancelled or superseded attempts remain auditable but cannot satisfy gates. Use explicit terminal-state precedence when cancellation races with an already completed remote merge: report actual merge, never a fictional reversal.

API command acceptance is not state-transition acceptance: a command validated against a lagging projection must still be revalidated by the workflow against authoritative state. Persist a command result (`accepted`, `applied`, `rejected`, with reason) and expose it to the dashboard. One idempotency key reused with different payload content returns a conflict, not the previous successful response. Lease outbox work with attempt fencing so a delayed dispatcher cannot override a newer completion.

## 8. Proposed API contract

All mutating commands require an idempotency key and expected version where applicable. Return `202` plus command/run IDs for background work; distinguish acceptance from completion. Return `409` for stale versions and `403` for insufficient authority.

| Endpoint | Contract |
|---|---|
| POST /v1/repositories | Register an authorized repository; does not make it eligible |
| POST /v1/repositories/{id}/profiles | Create an immutable draft execution profile |
| POST /v1/repositories/{id}/validate | Schedule baseline validation |
| POST /v1/runs | Ticket reference, repository ID, profile version, requested budget |
| GET /v1/runs/{id} | State projection, generation, source freshness, pending actions |
| GET /v1/runs/{id}/events | Authorized cursor-based SSE |
| POST /v1/runs/{id}/clarifications | Owner response tied to current generation |
| POST /v1/runs/{id}/plan-decisions | Approve/reject exact plan and requirement digests |
| GET /v1/runs/{id}/evidence | Versioned verification manifest and artifact links |
| POST /v1/runs/{id}/finding-decisions | Authorized false-positive adjudication with rationale |
| POST /v1/runs/{id}/merge-authorizations | Exact candidate and evidence digest; never a generic bypass |
| POST /v1/runs/{id}/cancel | Durable cancellation request, not a claim all side effects stopped |
| POST /v1/runs/{id}/resume | Explicit recovery action after revalidating prerequisites |
| POST /v1/hooks/{provider} | Provider-specific authenticated event intake |

Artifact download authorization checks current membership, not possession of an artifact ID. Logs and events are redacted and paginated/bounded. Test API ownership errors without revealing whether another tenant's object exists.

## 9. Verification and merge protocol

Compute an immutable verification identity over requirement/plan/profile/policy digests, base/head revisions, trusted suite revision, test package, and execution image. All verdicts refer to it.

Agent-generated tests cannot alone certify success. Trusted checks use a protected verifier definition and independently captured exit codes/results. Candidate code executes without verifier publishing credentials. Changes to tests, CI, dependencies, and policies are explicitly reviewed. Externally required GitHub checks must have the expected source identity; implementation workers cannot publish them.

Evidence authenticity and test completeness are separate checks. The evidence collector records the command/image/source digest, process exit or signal, start/end time, timeout/OOM status, and observed test counts. Reconcile parsed reports with the expected suite inventory; a fabricated JUnit file or exit code zero with no collected tests cannot satisfy a required suite. Treat candidate-written reports and logs as untrusted structured input. Maintain independent protected acceptance tests where feasible. Even a protected harness cannot prove arbitrary candidate code correct; document uncovered behavior and require review rather than claiming that a signed report makes all its contents true.

Final merge protocol:

1. Receive explicit human authorization for candidate SHA and evidence digest.
2. Serialize operations for the run/repository and recheck generation/cancellation/access.
3. Fetch current ticket material digest, PR head/base, review decisions, checks, and branch rules.
4. Reject stale evidence or unknown mergeability. Reconcile the actual target revision; run required integration checks or use the repository's configured merge queue.
5. Call merge with expected head SHA and the configured method, without bypass rights. If a queue is required, enqueue and wait rather than falling back to a bypassing direct merge.
6. Persist operation outcome; if the response is lost, query PR state before retrying.
7. Confirm merge remotely and update the ticket according to its configured status mapping. Observe pipeline results separately.

If the PR is queued, it remains pending: continue monitoring requirement/head/approval freshness, and remove it from the queue on cancellation or invalidation where supported. Define and test queue admission and final-check behavior in the GitHub spike. Repositories whose queue behavior cannot enforce the required gates remain ineligible for automatic platform merge; never silently substitute a direct merge. Cancellation may race with a remote merge already being committed, so always reconcile the final GitHub outcome.

After a confirmed merge, ticket synchronization is an independently retried operation (`pending`, `synced`, or `failed`). A Plane outage must not revert the workflow from `Merged`, repeat the merge, or close the ticket without verified source state. PR closure without merge is a separate terminal outcome.

Expected-head matching does not atomically freeze the base branch or ticket across providers. GitHub's integration rules cover base changes; ticket freshness is checked immediately before merge with generation invalidation when a change is observed. Cross-provider atomicity is not available. Record the last-observed ticket revision and surface a detected post-merge requirement change as follow-up work; do not claim impossible global transactional guarantees.

## 10. Context and models

Begin with exact source search and versioned documentation retrieval, plus pgvector semantic retrieval behind a common interface. Pin embedding model/dimension per index generation. Apply authorization predicates before content is returned; never retrieve globally and ask the model to filter tenants.

Use bounded structured-output agent loops with Pydantic validation. Separate planner, implementer, code reviewer, security reviewer, and tester configurations; different models are optional. Scope and repair limits are deterministic policy.

Model/provider selection remains a live-run gate: record an approved provider, region/data policy, model IDs, embeddings, token/cost limits, and representative evaluation results before sending source. Provider credentials are not needed for development with deterministic fake model/tool adapters. A fake mode must never be labeled as real agent verification.

## 11. Observability and operations

Use structured logs and OpenTelemetry-compatible trace IDs across run/attempt/tool/operation. Persist redacted decision summaries and evidence; do not store hidden chain-of-thought. Track queue delay, stage duration, repair rate, cost, verification incompleteness, and external-operation reconciliation.

Reserve budget before model/tool execution, reconcile actual usage after, and stop scheduling when the budget is exhausted. Provider cost accounting can lag; hard local token/time bounds supplement spending estimates.

Reservations are atomic across concurrent workers at both run and organization scope. Bound each call using its maximum allowed output and known input estimate; fail closed if required pricing/limit configuration is absent. Unknown provider outcomes retain a conservative reservation until reconciled or explicitly adjudicated. Do not release budget on a network timeout and immediately allow another full-budget call. Include repair cycles and external execution charges in the visible accounting.

Stop containers on deadline/cancellation, upload evidence before cleanup, and retain failed-run evidence according to policy. Test crash recovery, restoration of metadata/artifact consistency, and cleanup of orphaned containers. Docker named volumes are persistent storage, not backups or high availability.

Sandbox launch retries reuse a logical execution ID and reconcile existing containers before starting another. Kubernetes is not required to achieve this: the controller labels executions and persists attempt ownership/fencing. Heartbeats and timeout errors do not prove that an old process stopped; terminate and confirm or block replacement execution. Run restoration must revalidate live provider state and must not replay historical merge authorizations as new permission to merge.

## 12. Implementation gates and references

Ready now: module scaffold, contracts, schema, fake adapters, workflow tests, dashboard skeleton. Not yet ready: real agent runs, external PR creation/merge, or a claim of deployment readiness.

Required spikes: Compose ARM64/image compatibility and capacity; Plane CE API/webhook contract; GitHub permissions/rules and expected-head behavior; sandbox egress/credential isolation; provider evaluation and budget settings; pilot baseline checks.

Sources checked 2026-12-02:

- [Temporal small deployment](https://docs.temporal.io/self-hosted-guide/small-deployment)
- [GitHub pull request APIs](https://docs.github.com/en/rest/pulls/pulls)
- [Plane Docker Compose](https://developers.plane.so/self-hosting/methods/docker-compose)
- [Plane supporting services](https://developers.plane.so/self-hosting/govern/database-and-storage)
- [Plane self-hosting](https://developers.plane.so/self-hosting/self-hosting-101)
- [Docker Desktop networking](https://docs.docker.com/desktop/features/networking)

Documentation validates capabilities, not this system's implementation. Pin and exercise the selected releases during bootstrap.

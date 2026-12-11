# Implemented architecture

This deployment is a local, single-owner control plane. Temporal provides durable asynchronous workflows;
PostgreSQL stores product state, revisions, idempotency records, operational observations and commit-scoped
context. Execution adapters support Python with pytest/Ruff and bounded native Node/TypeScript. Model adapters support OpenAI,
Anthropic (Claude), Google Gemini, and OpenAI-compatible endpoints; model access is configured by role. It does not require LangChain or LangGraph.

```mermaid
flowchart TD
  User[Product owner / engineer] --> UI[React dashboard]
  UI --> API[Local FastAPI control plane]
  GitHub[GitHub Issues / PRs] --> Poll[Opt-in watcher / PR reconciler]
  Events[Signed GitHub / Linear / Jira events] --> Inbox[Webhook inbox + deterministic readiness]
  Inbox --> PG[(PostgreSQL + pgvector)]
  Poll --> PG
  API --> PG
  API --> Temporal[Temporal workflows]
  PG --> Dispatch[Deduplicated intake dispatcher]
  Dispatch --> Temporal
  Temporal --> Planner[Planning role]
  Planner --> Approval[Human plan approval]
  Approval --> Dev[Implementation role]
  Dev --> Tests[Independent test author]
  Tests --> Sandbox[Offline verification sandbox]
  Sandbox --> Review[Independent code + security roles]
  Review --> Publish[Verified PR publisher]
  Publish --> GitHub
  GitHub --> Human[Human merge]
```

## Requirements, approvals and retries

Backlog approval freezes a revision and content digest. Ticket intake deduplicates by repository,
provider, ticket identity and content digest. A changed requirement or plan invalidates its approval.
Ticket creation alone does not start paid work: automatic planning also requires explicit configuration,
a trigger label and readiness. All registered repository runs require human plan approval and manual merge.

Temporal records workflow history and bounded repair attempts. Database-backed run slots serialize active
runs per repository. Publishing and external operations reconcile ambiguous results before retrying.
Independent agents have separate role calls; code/security reviewers do not receive each other's verdicts
or the implementation agent's reasoning. Model reviews are fallible evidence, not proof of correctness.

## Commit-bound context

```mermaid
flowchart LR
  Commit[Validated repository + immutable commit SHA] --> Files[Checked snapshot files]
  Files --> Index[Markdown + Python AST + JS/TS export summaries]
  Index --> Vector[(pgvector: repository + commit partition keys)]
  Question[Requirement / review query] --> Vector
  Vector --> Verify[Verify snapshot and per-file digests]
  Files --> Exact[Exact path / qualified symbol lookup]
  Exact --> Verify
  Verify --> Prompt[Bounded context + file catalog + citations]
  Changes[All changed candidate files] --> Prompt
```

`retrieval.py` indexes documentation, Python code and JavaScript/TypeScript module text under `(repository_id, commit_sha)`, using the
registered slug as the stable repository identity. An immutable snapshot digest prevents replacing the
same commit's index with different content. Every query filters both identity fields and verifies file
digests against the caller's trusted snapshot. Exact path/qualified-symbol lookup uses those same gates.

The default index uses deterministic 128-dimensional signed token-hash vectors with pgvector cosine search;
it is a lexical approximation, not a learned semantic embedding. Read-only source snapshots come from
GitHub trees; this is not a mutable local working-directory index. Planning and implementation retrieve
baseline context. Workspace edits are explicitly labelled with their own digest; sealed-candidate reviews
index the new candidate SHA and always include all changed files. Old workflow histories retain their
original context behavior. Full file snapshots still feed verification; retrieval reduces model payloads,
not test coverage. Current source limits enforce `512 KB` per selected file, `5 MB` workspace size (`MAX_REPO_BYTES`), and `240 KB` per-PR candidate diff bytes (`MAX_CHANGE_BYTES`). Within `retrieval.py`, mandatory changed files and build manifests pack first into a `220,000`-character prompt budget (`MAX_CONTEXT_CHARS`), followed by ranked vector hits that fit; if mandatory changed files alone exceed `220,000` characters, retrieval fails closed so oversized work is split into smaller tickets.

An optional OpenAI embedding reranker uses `text-embedding-3-small` with 128 dimensions. It reranks the
locally retrieved candidates, not the whole repository. Set `SDLC_PAID_EMBEDDINGS=1` deliberately to enable
it. Batched results are cached; a durable claim prevents automatic retry charges after ambiguous failures.
Disabled, unavailable or failed embeddings fall back to local ordering. Repository text leaves the machine
only when the selected model/embedding adapter is explicitly used. See the
[embedding API specification](https://developers.openai.com/api/reference/resources/embeddings/methods/create).

## Execution and merge boundary

The live worker holds provider credentials and the Docker socket. The API and generated-code containers do
not. Generated code runs offline, non-root, with a read-only root filesystem, resource limits and no host
mounts or provider secrets. The dependency image and harness are trusted and pinned. Commands are strict
structured pytest/Ruff presets. Protected paths, manifests and existing regression tests are guarded.

Provider keys added via `scripts/configure_models.py` are written to `.secrets/providers/providers.env` (`chmod 0600`) and mounted read-only only into `live-worker` via `SDLC_PROVIDERS_ENV_FILE`, enabling zero-restart key updates without widening `api` or browser access. Model discovery and opt-in JSON compatibility checks execute inside `live-worker` via `ModelProbeWorkflow` while custom OpenAI-compatible endpoints enforce `https://` for remote hosts (loopback HTTP only for local hosts) and pre-request DNS resolution validation in `url_policy.py` to block private, link-local, metadata, and internal service addresses.

Verification includes lint/format, unit/acceptance tests and current-main regression tests; fresh independent
code and security reviews bind to the candidate SHA. When sandbox tests pass and `security_review` passes but `code_review` reports non-security findings (with remaining budget under the 10-call / 3-cycle ceiling), `LiveWorkflow` allows one bounded `live_repair` attempt followed by re-sealing, full sandbox re-verification, and fresh parallel code and security reviews before failing closed if findings remain. Stopped pre-PR live runs (`needs_attention`, `expired`, `cancelled`) also support explicit 1-click retry (`POST /v1/runs/{run_id}/retry`) using current model settings while preserving the approved ticket revision and dependency gates. PR reconciliation observes clean/behind/conflicted/
merged/closed states. Explicit recovery creates a fresh reviewed run against latest main. Expected-head
Git leases refuse external branch changes. The final merge remains a human action in GitHub. Legacy guarded
auto-merge code exists, but registered repository workflows force manual merge; it is not an enabled guarantee.

## Operations and production boundary

Health checks expose API, PostgreSQL/pgvector/schema, Temporal, live-worker/watcher, sandbox availability and
Docker filesystem capacity. The host doctor additionally checks physical disk, Compose and secret permissions.
Cleanup is attempted in `finally` for temporary containers/images/directories, including error paths. Cleanup
failure is recorded; a stopped Docker daemon or host crash can still leave resources requiring operator cleanup.

Compose ships public local-development database passwords; replace them with managed secrets before any
shared deployment. Provider keys and webhook secrets remain in ignored local files.

Compose publishes only a loopback gateway. Local-origin write checks are **not authentication or tenant
isolation**. Optional token mode adds shared-operator authentication (see below). Before shared production deployment, add individual identity/RBAC, tenant data authorization, a secret manager,
TLS ingress, backup/restore exercises, alerting/SLOs, hardened broker isolation and deployment change control.
This release's validation establishes local functional readiness, not those operational certifications.

| Implemented | Future work |
|---|---|
| GitHub Python + native Node/TypeScript registry and Repo Doctor | Vitest/Jest/Next.js, .NET/Java and other execution adapters |
| Manual/polling intake; signed normalized webhook inbox | Live Jira/Linear synchronization and outbound writes |
| Durable backlog, revision approval, direct SDLC handoff | Multi-tenant product access controls |
| Commit-scoped pgvector and exact lookup | Large-repository incremental indexing and retention UI |
| Local Docker Compose deployment | Kubernetes, distributed broker scheduling and HA |
| Manual merge and expected-head conflict recovery | Production policy-controlled automatic merge |

## Operator authentication and audit exports (Milestone 7)

`SDLC_AUTH_MODE=local` remains the default for the loopback-only deployment. Writes require an allowed
Origin and the dashboard client header. `token` mode adds a server-backed operator session: the login
secret is compared in constant time, sessions use random 256-bit tokens, only their SHA-256 hashes are
stored, and cookies are HttpOnly, SameSite=Strict and Secure by default. Sessions expire after eight
hours; logout revokes them and changing the operator token invalidates existing sessions. A global
20-attempt/minute login limit bounds brute-force attempts. Token mode is a shared operator credential,
not individual identity, SSO, RBAC or tenant isolation. The configured label and session fingerprint
provide attribution within that boundary.

All APIs require a valid session in token mode except GET health/auth status, POST login, and exact
signed webhook POST routes. Every non-webhook mutation still requires the allowed Origin/client header;
authenticated mutations additionally require the session CSRF token. Both `/api/webhooks/{provider}`
and `/v1/webhooks/{provider}` retain independent signature verification; authentication exemption does
not bypass HMAC verification. Auth failures do not start workflows or paid model calls.

```mermaid
sequenceDiagram
  participant O as Operator
  participant A as API
  participant D as PostgreSQL
  participant T as Temporal
  O->>A: Token sign-in (allowed Origin)
  A->>D: Hashed session, expiry and CSRF token
  A-->>O: HttpOnly session cookie + CSRF token
  O->>A: Approve exact revision (session + CSRF)
  A->>T: Command with server-derived actor
  T->>D: Approval snapshot + hash-chained governance event
  O->>A: Export audit bundle
  A->>D: Consistent read-only evidence snapshot
  A-->>O: JSON / Markdown with SHA-256 integrity digest
```

Repository mutations, backlog approvals and merge-policy changes record attribution transactionally.
Plan approval attribution crosses the Temporal command boundary and is persisted with its snapshot.
Run exports contain frozen requirements, recorded repository revisions/model configuration, approvals,
commit-index metadata, verification/reviews, last observed PR state, publication guard and usage records.
Missing historical fields remain null; no retrospective approval actor or successful test is fabricated.

The JSON digest covers the complete `bundle` using canonical sorted compact JSON (ASCII escaping,
UTF-8). Governance events also include a predecessor digest and their own digest. Exports contain only
relevant events, so gaps in sequence numbers are expected. Keep a trusted copy of the export digest
outside this database. Neither an unkeyed checksum nor a chain stored in the same database prevents
an administrator from rewriting records and recomputing hashes. Digital signing/WORM retention is
future work. Export access follows the same operator authentication as other run APIs.

Use `scripts/deploy.py` for rebuilds. It blocks below 2 GiB host free space, warns below 5 GiB, and prunes
only dangling images labelled `org.sdlc.build=true` before and after the deployment, including failure
paths. With at least 5 GiB headroom it asks Buildx to retain at most 512 MB of unused build cache;
below that threshold it prunes all unused build cache on the selected builder
(in-use/shared layers are not removable). This cache budget is host-builder-wide. It never removes volumes, running containers, tagged images, repositories or secrets. BuildKit
may retain shared layers, so image pruning alone cannot guarantee a host-wide disk reserve.
The deploy command rechecks the 2 GiB minimum after cleanup and fails readiness if headroom is still insufficient.


## Polyglot execution boundary (v1.0)

`stacks.py` centralizes adapter identity, source/test discovery, structured command presets, manifest
selection and role guidance. The immutable repository execution profile includes the selected adapter;
changing the profile invalidates readiness and requires a new baseline and approval. Old profiles
without an adapter retain Python behavior. No database row or historical run is deleted by this change.

```mermaid
flowchart LR
  Repo[Repository profile + revision] --> Doctor[Deterministic Repo Doctor]
  Doctor --> Python[python-pytest-ruff]
  Doctor --> Node[node-typescript]
  Python --> PY[pytest + Ruff trusted harness]
  Node --> JS[node:test + syntax or tsc trusted harness]
  PY --> Container[Offline non-root disposable container]
  JS --> Container
  Container --> Evidence[Commit-bound test evidence]
  Evidence --> Reviews[Separate code and security reviews]
  Reviews --> PR[Verified PR / manual merge]
  PR --> Audit[Reconciliation + audit export]
```

The Node harness runs fixed argv commands, never package.json scripts, arbitrary shell, npm/npx or
installation hooks. It copies candidate input into ephemeral workspaces, uses the same network-disabled,
read-only-root, non-root, capability-dropped, resource-bounded sandbox as Python, and keeps approved
runtime dependencies read-only. A trusted reporter consumes Node test events; candidate stdout is not
parsed as a passing test count. Failed, empty, skipped and disappeared baseline tests block publication.
Failure summaries retain test names and assertion details for bounded implementation repair.

Current-main regression assembly preserves both `tests/` and co-located `.test`/`.spec` files. Existing
tests and independent acceptance tests cannot be changed by implementation repair. Node acceptance
syntax/type corrections currently require a new reviewed run; Python's narrow AST lint repair is not
misapplied to another language. Syntax normalization does not rewrite Node source or change assertions.

`package.json`, lockfiles, tsconfig/build configurations, CI, Docker files, secrets and node_modules are
protected. `node --check` reports syntax evidence, not style or type correctness; `tsc --noEmit` is an
explicit additional type-check preset. Native Node 22.14 type stripping does not support JSX/TSX, enums,
decorators, path-alias rewriting or bundler/framework test transformations. Missing dependencies fail
baseline preflight before paid planning. Operators must provision reviewed immutable dependency images.

JS/TS context uses bounded text chunks and lexical declaration/export summaries under the same
repository/commit partition and checked-file digest controls as Python. These summaries are navigation
hints, not a semantic compiler AST or proof of symbol resolution. Exact source lookup remains authoritative.

v1.0 verifies the supported local control-plane workflows. It does not constitute unrestricted production
certification for arbitrary repositories: the 150-entry tree / 240 KB checked-source bounds remain,
full Next.js/Vitest framework applications need a further adapter, and tenant isolation, SSO/RBAC,
HA, production backup/restore and independent hostile-code containment are outside this release.
The Docker host is a trusted broker boundary, not a hardened multi-tenant untrusted-code service.

## Read-only analytics and board projections

`GET /v1/analytics` and `GET /v1/board` read PostgreSQL snapshots, ticket approvals and recorded PR
observations/recovery links. They do not call GitHub or model providers. Both require the normal
operator session in token mode and validate enumerated scope/window/mode parameters. Active scope is
bound to the selected repository; all scope is explicit and operator-wide (not tenant RBAC).
New simulation requests freeze their repository; legacy simulations without one map to the pilot.

The UI computes historical-attempt visibility without deleting evidence. Drawer actions reuse existing
backlog handoff and workflow command endpoints, including actor attribution, CSRF, readiness, approved
revision, current plan digest, blocking questions and idempotency checks. PlanReview is shared with the
run-detail view. Analytics is an evidence projection with disclosed retention/snapshot limits, not a new
source of workflow truth or production deployment telemetry. No charting dependency was added.

## Epic planning and dependency governance

The `/v1/epics` API stores `epics` and immutable approved `epic_versions` in PostgreSQL (schema 13).
AI requests reuse the durable `backlog_jobs` worker, with an upgraded repository-grounded epic-planning prompt/schema (repository tree, scoped source excerpts, open GitHub issues, ticket `size`, `likely_files`, and risk-to-ticket `affects` links), frozen repository profile, bounded clarification rounds and request deduplication. One-step `Create & generate` flows create a draft epic and enqueue planning atomically after paid consent. Planning includes proposed pre-mortem risks; human review, not model output, authorizes materialization. One transaction creates approved backlog items with `epic_id`, `epic_revision`, `epic_risks` (which propagate into downstream `live_prepare` context), and revision-bound dependency edges. Pending unmaterialized epics also surface in `/v1/board` and Execution queue banners. The existing backlog handoff then enters Temporal and stops for implementation-plan approval (or follows `auto_when_clear` policy for zero-question plans).

Dependency validation is deterministic, repository-scoped and cycle-checked. Direct handoff, publication,
normalized intake and fresh-ticket execution checks fail closed for unmet prerequisites. A persistent
GitHub issue-to-backlog revision link preserves provenance even after backlog edits. Only confirmed live
merge snapshots satisfy prerequisites. Priority/sequence changes use separate CAS scheduling revisions
and governance events; they never grant execution approval. Existing free-text dependencies are not
interpreted as enforceable links. The UI queue is advisory; no autonomous scheduler or cross-repository
DAG execution is introduced. The same shared operator access boundary applies to epic approvals.

### Product planning and workspace presentation

The [architecture SVG](docs/diagrams/sdlc-studio-architecture.svg) and
[PNG image](docs/diagrams/sdlc-studio-architecture.png) show product planning before execution:
product goal → AI/manual proposal → human epic approval → approved backlog → dependency-aware
queue → explicitly authorized planning → human plan approval → isolated implementation and review.
Epic AI drafting uses the configured planning adapter and durable backlog jobs; it does not bypass
workflow approval or automatically execute a dependency graph.

Epic planning and Execution queue are separate dashboard tabs. Expandable ticket/risk editors,
advanced settings and historical evidence are presentation state only: collapsing never changes
persisted requirements, drops unsaved field values, grants approval or starts paid work. Blocking
questions and current failure summaries remain visible. API failures reopen supporting epic details
for correction. System health keeps every status and disk warning visible; only diagnostic help folds.

## LangSmith observability and evaluation boundary

SDLC Studio uses the native `langsmith` SDK directly inside `live/tracing.py`, `live/models.py`,
`live/activities.py`, `live/sandbox.py`, `live/worker.py`, `backlog/worker.py` and `prs/service.py`
without adding LangChain or LangGraph orchestration dependencies. Tracing is opt-in and disabled by
default (`LANGSMITH_TRACING=false`). Only the privileged `live-worker` holds `LANGSMITH_API_KEY`; the
API, dashboard and offline verification sandboxes never receive it.

Root trace UUIDs derive deterministically via SHA-256 RFC 9562 UUIDv7 encoding (`root_run_id`) and feedback IDs derive via `uuid5` from `run_id` inside activity
and persistence boundaries, preserving Temporal workflow replay compatibility. Root traces are registered at the entry of `@guarded` `live_prepare` before child spans open, and trace links plus `dotted_order` persist in
PostgreSQL `run_traces` (schema 16) so multi-attempt or cross-worker activity spans attach cleanly under the original root trace. Structured model calls pass OpenAPI 3.0 `responseSchema` natively on Gemini alongside `pydantic` normalization guardrails. `SDLC_TRACE_MODE` supports `scrubbed`
(recursive key/secret redaction and 64 KB field caps), `metadata_only` (strips prompts, source files
and outputs, retaining role, model, token usage, latency and status) and `off`. Telemetry failures
emit an allowlisted `langsmith_trace_failed` diagnostic event and never block runs or trigger paid retries.

Prompt instructions live in the versioned registry `live/prompts.py` (`python-v26-commit-context` / `epic_architect` `v2`) with SHA-256 digests and optional
explicit CLI sync to LangSmith Prompt Hub. Offline seeded-defect, planning, and sandbox execution benchmarks in `sdlc_platform.evals`
(`scripts/run_evals.py`, covering **66 curated multi-stack & adversarial cases across 7 suites**: `security_review`, `code_review`, `planner_quality`, `epic_architect`, `implementer_e2e`, `test_author_mutation`, and `repair_loop`) support zero-cost `--mode dry-run` CI gating, `--mode live-local` multi-trial `pass@1`/`pass^k` + Cost/Quality/Latency Pareto benchmarking, `--mode live` experiments via `langsmith.evaluation.evaluate()`, and sanitized production failure harvesting (`scripts/harvest_eval_case.py`). See [LangSmith observability and evals](docs/langsmith-observability-and-evals.md).


### Direct intake and custom endpoint hardening

Direct run creation uses a PostgreSQL transactional dispatch outbox (schema 17), sharing the repository reservation transaction with its frozen request. The watcher claims leased intents and reconciles Temporal by the original workflow ID and request digest after ambiguous responses. This closes the gap between committing a reservation and starting a workflow; it does not claim distributed exactly-once delivery. Temporal ID reuse is rejected, and duplicate requests preserve the original model configuration.

Custom OpenAI-compatible HTTP requests use a dedicated transport that resolves and validates the destination, connects to that validated IP, and retains the original Host and TLS server name. TLS verification stays enabled, redirects are disabled, and environment proxies are ignored for these requests. This prevents a second DNS resolution from changing the destination after validation. Operator-approved local endpoints remain supported.

## Product Owner portfolio and delivery acceptance

Schema 18 adds `product_projects` and `epic_delivery`. `/v1/product-owner` projects
existing epics, backlog revisions, live run snapshots and PR observations into a
cross-repository hierarchy and decisions inbox. It uses the existing operator
session/CSRF boundary; projects are organizational groups, not security tenants.

```mermaid
flowchart LR
  Project[Project: outcome and owner] --> Epic[Epic planning and approved scope]
  Epic --> Story[Versioned stories and dependencies]
  Story --> Run[Live run and verification evidence]
  Run --> PR[Human merge in GitHub]
  PR --> Review[Product Owner outcome review]
  Review --> Closed[Closed: acceptance and explicit deferrals]
  Closed --> Reopen[Reopen with reason and retained history]
```

A repeatable-read overview supplies a semantic evidence digest. Closure rechecks it
under the backlog governance advisory lock, requires success-criteria confirmation
and explicit unfinished-story deferrals, and records the actor, timestamp, epic/story
revisions and digest in the existing audit chain. Intake, retry and recovery share
that lock so paid work cannot race past a closure decision. Locks are acquired in
backlog-before-intake/recovery order. Pending intake, active runs and unsettled jobs
block closure. A merge observation is delivery evidence, never deployment proof.
Planning approval and delivery acceptance remain separate state machines.

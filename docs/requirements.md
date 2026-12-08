# Agentic SDLC Platform — Product Requirements

Version: 1.3
Date: 2026-12-02
Status: Product roadmap with a bounded Python pilot implemented; see [project-audit.md](project-audit.md).
Implementation status: This document describes intended behavior, not an implemented or production-validated system.

## 1. Purpose and continuity

Build a standalone platform that turns authorized business requirements into independently reviewed, tested, and human-authorized merges in connected GitHub repositories. A dashboard exposes progress, evidence, costs, failures, and decisions throughout the asynchronous workflow.

This document is the reference for future design and implementation sessions. Read it before changing scope. Record material decisions and update affected requirements explicitly; do not infer that features described here already exist.

The goal is a credible working proof of concept before a broader launch. Success means demonstrated, traceable behavior, not a promise of perfect code. Passing tests and agreement among agents cannot guarantee absence of defects.

## 2. Decisions and scope

| Topic | Baseline |
|---|---|
| Product | Separate, reusable SDLC platform; not embedded in a single target application |
| Initial audience | Owner-operated POC, followed by a possible broader launch |
| Local deployment | Docker Compose for the POC; Kubernetes is a future option, not an initial prerequisite |
| Source control | GitHub initially |
| Ticket provider | Plane Community Edition is the selected planning baseline following the open-source recommendation; validate the chosen edition/version during setup |
| Future integrations | Jira Cloud and Linear via adapters; not required for the first POC |
| Database | PostgreSQL; pgvector is an extension within PostgreSQL, not a separate vector database |
| Agent execution | Asynchronous, independently isolated workers with scoped identities and tools |
| Verification | Independent code/security/test review plus trusted CI |
| Human control | Explicit plan approval and explicit final merge authorization |
| POC approval policy | The same human may initiate and approve; agents cannot approve themselves |
| Completion | Human-authorized merge through GitHub protections |
| Deployment | Existing repository pipeline owns deployment; platform does not implement or manage deployment |

Plane Community Edition is open source; Jira and Linear free hosted plans are not equivalent to open-source software. Self-hosting, model calls, and execution resources may still cost money. Use a separate ticket-provider integration rather than embedding or modifying the ticketing product for the POC.

### Included

- Repository onboarding, eligibility checks, and versioned execution profiles.
- Explicitly authorized ticket intake and requirement clarification.
- Planning, risk assessment, and plan approval.
- Isolated implementation, unit-test creation, and documentation updates.
- Independent verification, regression execution, bounded repair, and escalation.
- Evidence-backed dashboard, approvals, audit records, and controlled merge.
- Observation of existing pipeline status when accessible, without claiming deployment success from merge alone.
- One ticket targeting one repository per run; initial candidate stacks are Python and Node.js/TypeScript.

### Excluded from the first POC

- Universal compatibility with arbitrary repositories or languages.
- Coordinated multi-repository implementation and release.
- Automatic execution of every new or edited ticket.
- Public self-service signup, subscription billing, and marketplace features.
- Autonomous approval, branch-protection bypass, or unrestricted delegation.
- Deployment provisioning, deployment-pipeline replacement, production release management, or rollback execution.

## 3. Ownership and sources of truth

| Information | Authority |
|---|---|
| Business requirement and acceptance criteria | Ticket provider; captured version governs the current run |
| Technical specs, architecture decisions, agent instructions | Versioned repository documentation, linked to tickets |
| Source and PR state | GitHub |
| Lifecycle transitions | Durable orchestrator |
| Execution and verification policy | Maintainer-approved versioned policy registry |
| Test and review evidence | Versioned evidence records and referenced artifacts |
| Displayed progress | Dashboard read model derived from authoritative events |

Markdown and ticket descriptions serve different purposes. Agents use both. RAG is a retrieval aid, not the authority for requirements, approvals, access permissions, or source code. The dashboard does not independently change authoritative state.

## 4. Roles and permissions

| Role | Responsibility |
|---|---|
| Administrator | Manage integrations, memberships, organization policy, and access |
| Repository maintainer | Approve execution profiles, protected changes, and operational exceptions |
| Requirement owner | Resolve ambiguity and approve requirement/plan versions |
| Contributor | Submit eligible work and start authorized runs |
| Human reviewer | Evaluate final evidence and authorize the exact proposed change |
| Viewer | Read permitted runs and evidence |
| Agent worker | Execute only the delegated task within scoped permissions |
| Merge service | Execute an authorized merge after independently checking all gates |

Backend authorization and GitHub controls enforce permissions. UI visibility is not enforcement. Ticket assignment does not grant repository access.

For the solo POC, one person may fill the human roles. The application must record this as pilot policy, not claim separation between two humans. Later organizations can require distinct initiator and final approver.

The platform GitHub App should create PRs, while the human account reviews them subject to GitHub rules. Never fabricate an approval or bypass a rule when GitHub disallows the requested review. The implementation worker cannot access merge credentials.

## 5. Repository onboarding

Before execution, a maintainer approves a versioned profile containing:

- Repository, target branch, ownership, and supported runtime/toolchain versions.
- Dependency installation, build, lint, type-check, and test commands.
- Required local services, test fixtures, and external-service substitutes.
- Allowed working paths and protected files, including CI, policy, and ownership definitions.
- Documentation and agent-instruction locations.
- Network allowlist, dependency registries, and credential requirements.
- Required verification suites, reviewers, resource limits, and cost limits.
- Merge strategy and existing pipeline triggers, where relevant.

Validate the profile by running baseline checks in isolation. A repository with failing required baseline checks or inadequate setup remains `Setup required`. Establishing or repairing the baseline is separate work; do not disguise it as successful autonomous verification.

Record baseline results against a commit. Reassess baseline health when the target branch changes. Repository instructions cannot override platform policy. Execution-profile changes require approval and revalidation.

## 6. Requirement intake

Start from an explicit authorized dashboard action for the POC. Normalize provider data into a common contract so another ticket adapter does not require rewriting the workflow.

The requirement must include:

- Business objective and expected behavior.
- Observable acceptance criteria.
- Scope and exclusions.
- Relevant security, compatibility, performance, accessibility, and other constraints.
- Dependencies and a named requirement owner.

Capture the provider identity, ticket ID, revision or content digest, retrieval time, and referenced attachments. Assess whether the request is actionable and supported. Missing or conflicting information creates an explicit clarification request; consequential assumptions require owner approval.

Preserve traceability:

`Requirement revision → acceptance criteria → approved plan → candidate → tests/reviews → human decision → merge`

### Requirement changes

- Material changes to scope, acceptance criteria, or constraints pause dependent work and invalidate the plan.
- Preserve existing branches and evidence; do not silently discard work.
- Unrelated comments do not automatically invalidate a plan.
- Uncertain classifications require owner review.
- Recheck requirement freshness before implementation, final handoff, and merge authorization; do not rely exclusively on webhooks.

## 7. Planning and approval

The planning agent examines a recorded base revision and produces:

- Interpretation of the requirement and affected components/interfaces.
- Proposed steps, dependencies, and unresolved questions.
- Risk assessment and protected-path implications.
- Acceptance-criterion-to-test mapping.
- Documentation and migration implications, when applicable.
- Estimated execution budget, explicitly labeled an estimate.

Flag changes involving authentication, billing, tenant isolation, migrations, dependencies, and workflow configuration.

Every POC run requires explicit human plan approval bound to the requirement and plan versions. Material changes require new approval. Elapsed waiting time alone does not prove evidence is stale; approval waiting/expiration policy is configurable.

## 8. Isolated implementation

Create a disposable workspace and dedicated branch from the recorded base commit. The implementation worker can edit approved paths, write code/tests/docs, execute approved commands, and submit a draft PR through a restricted integration service.

It cannot approve or merge changes, access production credentials, modify trusted verification policy, weaken tests to hide failures, or expand scope without returning to planning. New dependencies must pass configured dependency and maintainer-review policy.

Outputs include the candidate SHA, diff, PR, change summary, local check results, and limitations. Logs must be redacted. Workspace isolation includes filesystem, process, network, credential, and resource boundaries; separate prompts alone are insufficient.

## 9. Testing requirements

| Level | Required purpose |
|---|---|
| Unit | Verify changed logic, boundaries, and error handling |
| Integration | Verify database, API, queue, and service interactions |
| End-to-end | Exercise affected user journeys and configured critical paths |
| Regression | Re-run existing tests to detect unintended behavior changes |
| Nonfunctional | Apply relevant security, accessibility, performance, and compatibility checks |

Regression testing includes tests across levels; it is not necessarily a separate test type.

- Implementation includes appropriate unit tests and updates to existing tests.
- Bug fixes include a reproducing test where feasible, preferably demonstrating failure on the base and success on the candidate.
- Every acceptance criterion maps to automated evidence or an explicit authorized manual verification.
- Trusted CI runs the profile's required suites for the candidate. Fast development checks do not replace required final suites.
- Coverage is supporting evidence, not proof of correctness.
- Missing, skipped, timed-out, or inconclusive required checks are not passes.
- Agents may not reduce the suite manifest, delete tests, weaken assertions, or lower thresholds to obtain a passing result.
- Inconsistent or flaky required tests block verification until resolved or addressed through an approved, auditable policy change. There is no automatic quarantine in the POC.
- External integration mocks cannot establish real provider behavior; record what remains unverified.

## 10. Independent verification

Run code review, security review, independent test/acceptance review, and trusted CI against the same candidate.

Each worker has its own environment, context, and scoped identity. It receives requirements, the approved plan, and source evidence, not just the implementer's explanation.

Each result records:

- Candidate SHA, base revision, requirement/plan versions, and policy version.
- Reviewer identity and model/prompt/tool configuration versions.
- Findings, severity, source locations, supporting evidence, and requested corrections.
- Acceptance criteria evaluated, checks performed, and limitations.
- `Passed`, `Failed`, or `Inconclusive` result.

Independent tests may be proposed as committed changes or executed as a separately versioned test package. Record the package digest and execution environment. Any committed change creates a new candidate and restarts required verification.

Missing reviewers and disagreements block the gate; majority voting does not establish correctness. Authorized humans can document a finding as a false positive, but the platform must distinguish that adjudication from bypassing a real failure. No generic 'ignore all failures' action is permitted.

## 11. Repair, retries, and budgets

The orchestrator consolidates actionable findings and schedules bounded repairs. Every new candidate invalidates previous candidate-specific evidence. For the POC, rerun all required verification after a candidate change.

Distinguish failure classes:

- Product defect: repair and verify again.
- Temporary infrastructure/provider failure: bounded retry with backoff and provider guidance.
- Ambiguous requirement: clarification and replanning.
- Reviewer disagreement: human adjudication.
- Exhausted budget or repeated failure: stop with actionable evidence.

Proposed configurable starting settings, to validate during technical design:

- One concurrent implementation per repository; architecture permits later concurrency.
- Three repair cycles.
- Three transient retry attempts unless operation-specific policy requires fewer.
- Execution-time, cost, token, and concurrency limits must be set before enabling runs.
- Human waiting time is tracked separately; reminders and expiration are configurable rather than fixed requirements.

Assign one retry owner per operation. Temporal and agent-local logic must not independently retry the same external side effect without coordination.

## 12. Human approval and controlled merge

A candidate is ready for human review only when:

- Requirement snapshot and approved plan are current.
- Required reviews and checks pass for the current candidate.
- Acceptance criteria have verification evidence.
- No unresolved blocking findings remain.
- Protected changes have designated authorization.

Present the diff/PR, requirement links, test results, findings and resolutions, limitations, and cost. The human explicitly authorizes the final candidate. Record approval identity, time, versions, and policy.

The restricted merge service rechecks current head, approval validity, authorization, required statuses, and mergeability immediately before acting. Use GitHub's expected-head checks or equivalent protection to prevent merging a different head during a race. A stale candidate must return to verification/review rather than silently merge.

Honor GitHub branch protections and configured merge strategy. Validate final integration when the target branch changes; use merge-queue or up-to-date checks where configured. Distinguish a new reviewable change from identity changes introduced by merge mechanics; neither allows stale test results to establish integration correctness.

## 13. Deployment boundary

The platform's success endpoint is confirmed merge, not deployment. Existing repository pipelines remain responsible for builds/releases/deployment after merge.

- Do not provision or rewrite deployment workflows as part of normal runs.
- Onboard the pipeline trigger contract: merge, tag, release, or manual trigger.
- Verify integration credentials generate expected CI events; do not assume all GitHub token types trigger workflows identically.
- Show accessible pipeline links/status as observation only.
- A merged change is not automatically deployed or production-verified.
- Pipeline failure after merge is surfaced as a separate observed outcome; it does not cause an automatic revert or another development run.
- Future deployment management requires separately agreed requirements.

## 14. Dashboard and state model

The dashboard answers: what requirement is being processed, what actually completed, what evidence supports it, what is blocked, who must act, and what happens next.

Views include connected repositories/readiness, work queue, run timeline, requirement/plan versions, worker activity, PR/diff links, test results, review findings, approvals, cost, and audit history.

Support authorized clarification, plan approval/rejection, final review/authorization, cancellation, and controlled recovery. Do not display private model reasoning; use concise decision summaries and tool evidence.

Primary lifecycle:

`Submitted → Assessing → Planning → Awaiting plan approval → Queued → Implementing → Verifying → Ready for human review → Awaiting merge → Merged`

Branches include `Awaiting clarification`, `Repairing`, `Needs attention`, `Failed`, `Cancelled`, `Superseded`, `Expired`, and `Closed without merge`.

Persist transition reasons, timestamps, responsible identities, and evidence. Worker heartbeat means alive, not successful. Display synchronization delays as stale/unknown rather than inventing a live state. Reconnection reconstructs progress from durable records.

## 15. Reliability and synchronization

- Authenticate incoming integration events and persist accepted deliveries before acknowledgment.
- Deduplicate events and prevent feedback loops from platform-generated ticket updates.
- Reconcile missed/out-of-order events against provider state.
- Make externally visible operations idempotent or reconcile their results before retrying.
- Recover from a worker crashing after branch/PR creation without duplicating it.
- Record heartbeats, detect abandoned execution, and clean up resources.
- Recheck permissions and lifecycle state before external writes.
- Reject late results from cancelled, expired, or superseded attempts.
- Cancellation stops new actions and attempts to terminate active work; report already-completed side effects and any remaining resources.
- Do not claim cancellation reversed a merge or other completed external action.
- Keep queued merges pending and revoke them on invalidation/cancellation where supported; confirm remote outcomes when cancellation races with merge.
- Retry post-merge ticket synchronization independently. A ticket-provider outage must not repeat a successful merge or erase its recorded success.
- Detect concurrent conflicts and revalidate integration; independent branches alone do not prevent semantic conflicts.

## 16. Security, data, and audit

- Scope organization/repository access across relational records, retrieval, artifacts, caches, logs, and workers.
- Keep integration credentials and merge authority outside implementation environments.
- Prefer short-lived credentials and enforce controlled network egress.
- Treat requirements, source files, attachments, and retrieved content as untrusted inputs.
- Repository setup scripts and tests execute under the same sandbox restrictions as other untrusted code.
- Separate the agent controller's capabilities from repository command/test processes. Scope every tool capability to the active run generation and attempt.
- Validate expected suite execution and test counts as well as exit status; an empty or fabricated report cannot count as a successful required suite.
- Never use production data in tests without explicit authorization and sanitization.
- Apply provider, residency, retention, and redaction policy to model inputs and stored evidence.
- Audit decisions, versions, external actions, approvals, overrides, and policy changes.
- Define backup/restore and deletion procedures before production use.

## 17. Storage and proposed technical boundaries

PostgreSQL is the platform database. pgvector provides semantic retrieval inside PostgreSQL; no separate Chroma or Qdrant service is planned.

Relational data includes memberships, repository profiles, requirement/plan snapshots, run projections, findings, approvals, integration receipts, and artifact metadata. Vector records include chunk content/references, embeddings, source versions, and authorization metadata.

Use exact file/symbol search alongside semantic retrieval. Verify code against the checked-out revision. Handle document updates/deletions and embedding-version changes; stale or revoked content must not be supplied to agents.

Large reports and logs may use file/object storage with PostgreSQL references. This is an artifact-storage implementation decision, not a separate vector database. Do not force every binary artifact into PostgreSQL solely because PostgreSQL is the database choice.

Proposed components, subject to technical design:

- Web dashboard: visibility and authorized actions.
- Python/FastAPI: integration and platform APIs.
- Temporal: authoritative durable workflow lifecycle; its persistence is managed separately from application records.
- LangGraph: bounded reasoning/tool steps within isolated workers.
- PostgreSQL/pgvector: metadata, dashboard projections, and context retrieval.
- Artifact storage: evidence files and reports.
- GitHub App/trusted CI: scoped repository operations and enforced checks.

Avoid duplicate workflow engines or competing approval state machines. Docker Compose is the local POC deployment baseline. Kubernetes was considered and superseded by Compose for this phase. Compose does not by itself establish the required sandbox security boundary.

The platform uses PostgreSQL as its database and adds no dedicated vector service. Plane is a separate upstream product whose supported self-hosted distribution may require Redis/Valkey, RabbitMQ, and object storage. Those are Plane dependencies, not replacements for the platform database; verify the pinned release's actual requirements before deployment.

## 18. POC acceptance tests

| Scenario | Required result |
|---|---|
| Valid ticket and eligible repository | Produces independently verified code and completes a human-authorized merge |
| Missing or conflicting criteria | Requests clarification before implementation |
| Requirement changes after approval | Invalidates dependent plan and pauses work |
| Duplicate ticket/webhook event | One logical run; no duplicate PR |
| Worker crashes after PR creation | Recovery locates the existing PR |
| New logic or bug fix | Appropriate unit tests and criterion-linked evidence are included |
| Required regression test fails | Verified handoff and merge remain blocked |
| Test skipped, timed out, or inconsistent | Incomplete verification is visible and blocks the gate |
| Candidate changes after approval | Stale approvals/evidence cannot authorize it |
| Reviewers disagree | Human escalation with evidence |
| Unauthorized file/tool/network operation | Denial and audit event |
| Cross-organization context request | Access denied before model input |
| Cancellation races with completion | Late results cannot advance the cancelled run |
| Integration access revoked | Dependent actions stop |
| Dashboard reconnects | Restores authoritative current state |
| Target branch changes | Applicable integration checks are rerun |
| Cost/retry limit reached | Execution stops with clear recovery options |
| Platform merge occurs | Existing pipeline trigger contract is respected |
| Pipeline fails after merge | Separate observed failure; no false deployment claim or automatic rollback |

Validate on representative supported repositories, ideally one Python and one Node.js/TypeScript project. Include seeded defects and negative scenarios; finishing a workflow does not establish reviewer effectiveness.

Track criterion coverage, detected/missed seeded defects, false-positive findings, human review effort, repair frequency, latency, and cost per accepted change. Set performance and quality thresholds using the pilot workload rather than inventing production claims.

## 19. Next work and outstanding technical decisions

Technical design and pilot assessment are recorded in [technical-design.md](technical-design.md) and [pilot-repositories.md](pilot-repositories.md). The staged development plan is in [implementation-plan.md](implementation-plan.md). Do not begin implementing unapproved scope based solely on this document.

### Pilot selection

- Confirm actual GitHub URLs, ownership, and access.
- Choose bounded, non-production-critical tickets with clear acceptance criteria.
- Prefer reproducible builds and existing tests; validate baseline first.
- Any candidate Next.js web application is a potential pilot, not a confirmed eligible repository. Reinspect actual locations, remotes, and baseline checks before onboarding.
- Select a second repository with a different supported stack to demonstrate portability.

### Technical design must settle

- Service/module layout, API contracts, schema, and durable event/state model.
- GitHub App permissions, CI trust boundary, and atomic merge authorization behavior.
- Plane Community Edition version, deployment, required API capabilities, and webhook validation.
- Sandbox technology, dependency installation controls, and test execution design.
- Model providers, task routing, data policies, and budget defaults.
- Retrieval ingestion, access controls, versioning, and evaluation.
- Local development environment, artifact storage, and telemetry.

### Before broader production launch

- Hosting/residency, identity provider, and organizational approval policies.
- Capacity, availability, recovery-time/recovery-point targets, and incident ownership.
- Retention/deletion, backup restoration tests, and enterprise security assessment.
- External customer onboarding, quotas, and support expectations.

## 20. References and decision history

Documentation references are decision context, not a substitute for checking the versions selected during implementation:

- Plane editions: https://developers.plane.so/self-hosting/editions-and-versions
- Plane Community Edition: https://plane.so/open-source
- pgvector: https://github.com/pgvector/pgvector
- Temporal activities: https://docs.temporal.io/activities
- LangGraph: https://docs.langchain.com/oss/python/langgraph/overview
- GitHub review rules: https://docs.github.com/en/pull-requests/how-tos/review-pull-requests/approving-a-pull-request-with-required-reviews
- GitHub token/workflow behavior: https://docs.github.com/en/actions/concepts/security/github_token
- GitHub merge queues: https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/configuring-pull-request-merges/managing-a-merge-queue

| Date | Decision |
|---|---|
| 2026-12-02 | Consolidated requirements into a separate project. PostgreSQL retained with pgvector inside it. POC-first audience established. Plane CE adopted as the open-source planning baseline. Endpoint revised to human-authorized merge, with deployment owned by existing pipelines. Solo pilot may initiate and approve while independent verification and repository protections remain mandatory. |
| 2026-12-02 | Began technical design and read-only pilot inspection. Chose Docker Compose for the local POC after considering Kubernetes. Documented Plane's separate supporting-service dependencies. No live agent runs or deployments authorized by this documentation step. |
| 2026-12-02 | Pre-implementation review corrected local webhook delivery assumptions, Python package naming, agent/command isolation, evidence completeness, queue/cancellation handling, post-merge synchronization, budget concurrency, and durable command validation. See design-review.md for findings and validation gates. |

## Incremental implementation decision — 2026-12-02

The first executable Python slice accepts a manually entered ticket or an open GitHub issue plus explicit run acceptance criteria, uses the dedicated task-tracker sandbox, and ends at PR publication with GitHub CI and human merge handled in GitHub. Plane remains a later ticket adapter; it is not deployed. OpenAI is the initial selected provider, with an interchangeable Anthropic adapter and per-role model configuration added at the owner’s request. This bounded slice does not supersede the broader enterprise requirements or claim their completion. See [live-pilot.md](live-pilot.md) for implemented controls, limits, and remaining work.

## Implemented state and approval reconciliation — 2026-12-02

The enterprise lifecycle in section 14 is the target, not a list of currently implemented
API states. The [project audit](project-audit.md) maps the actual live and simulation states
and identifies unimplemented capabilities. The current live completion state is `pr_opened`;
GitHub CI/review/manual merge remain outside the orchestrator. New live runs allow three
optional discussion calls before approval, independently of seven execution calls and two
repairs. Blocking questions remain in `awaiting_plan_approval`, not a terminal failure.
Every planner reply creates a fresh approval-bound version; scope/criteria changes still
require a new live run. These pilot decisions supersede the proposed numeric defaults for
this slice only. PostgreSQL/Temporal/React/FastAPI and direct provider adapters are used;
LangGraph, RAG ingestion/retrieval, Plane and platform merge are not implemented.

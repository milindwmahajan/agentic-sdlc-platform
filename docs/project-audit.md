# Project requirements and implementation audit

Date: 2026-12-02 (America/Chicago). Scope: local platform requirements, source, state
transitions, approval and evidence gates, provider boundaries, tests, and deployed services.

## Verdict

Follow-up on 2026-12-03: feature-specific checks were separated from generic Python
task verification, with contract identity included in plan approval. A second distinct
live task (GET /version) completed and produced PR #3 with no repairs. Latest platform
validation: 163 backend tests and 13 browser tests passed, plus real Temporal fixtures.
Remote CI could not be read with the current token. See [the detailed evidence and
limitations](next-task-readiness.md). This does not change the enterprise gaps below.

The bounded, owner-operated Python ticket-to-PR pilot works on the paths tested below.
The full enterprise product requirements are not complete. Do not describe this as an
arbitrary-repository platform, a production service, or a guarantee of defect-free code.
No additional paid model calls or GitHub writes were made for this audit. The earlier
real PR and real discussion validations remain separate evidence, not repeated claims.

## Requirement coverage

Follow-up: dashboard model selection is now implemented for all five agent roles, with
PostgreSQL defaults, per-run overrides, and approval-bound configuration. Validation
now totals 150 backend and 13 browser tests; deployed profile persistence and read-only
OpenAI model access checks passed. No additional paid generation run was made. See
[model configuration](model-configuration.md) for setup and the remaining provider limits.

| Area | Implementation and evidence | Remaining scope |
|---|---|---|
| Intake | Manual requirement or open GitHub issue; explicit ACs; content digest and freshness checks | Plane/Jira/Linear adapters; webhook inbox; external ticket synchronization |
| Repository eligibility | One fixed Python profile, approved tree, locked dependencies, baseline checks | General onboarding UI/API, Node/TypeScript and second pilot; automatic re-onboarding is absent |
| Planning | AC mapping, risks/decisions, three optional discussion calls, blocking questions, version history | Scope changes require a new live run; no live in-place requirement supersession |
| Approval | Backend checks current state/revision/digest; commands deduplicated; questions block approval | Authenticated identities, per-role authorization, organizational separation of duties |
| Implementation | Model-generated code/new unit tests/docs; protected paths; bounded preflight and repairs | Broader stacks, dependency/migration workflows |
| Testing | Offline disposable sandbox; lint, new tests, unchanged baseline regression; trusted pilot documentation contract | General repository test profiles and nonfunctional policies; hostile-code-resistant evidence publisher |
| Review | Independent model calls/contexts, code/security assessment, candidate-bound evidence, blocking findings vs advisories | Different credentials/process identities per agent; seeded-defect effectiveness evaluation at scale |
| Publication | Deterministic commit; fixed run branch; freshness checks; branch/PR reconciliation; no overwrite of changed head | Automated authoritative CI ingestion and platform-controlled final authorization/merge |
| Dashboard | Polling read model, state/reasons, plan discussion, evidence, diagnostics, usage | Full history pagination, external CI reconciliation, authenticated audit identity |
| Persistence | Temporal workflow history; PostgreSQL projection and diagnostics; command/budget recovery tested | Atomic durable dispatch/outbox and operator recovery; tested backup/restore |
| Providers | Protocol with OpenAI and Anthropic adapters; per-role configuration bound to approval | Anthropic paid integration unverified; dollar budget enforcement absent |
| Retrieval | PostgreSQL with pgvector installed | No ingestion, vector search, RAG authorization or retrieval evaluation implemented |
| Deployment | Local Compose; loopback gateway; existing repo pipeline owns downstream deployment | No Kubernetes packaging, public tenancy, high availability or platform-managed releases |

Actual runtime: Python/FastAPI, Temporal, psycopg/PostgreSQL, React/TypeScript/Vite,
Docker broker/sandbox, direct model-provider adapters. LangGraph and SQLAlchemy/Alembic
remain design proposals; they are not dependencies of the running implementation.

## Actual live states and allowed transitions

| State | Meaning / next transition | Owner actions |
|---|---|---|
| `planning` | Read source/baseline and propose plan; failure → `needs_attention` | Cancel |
| `awaiting_plan_approval` | Plan ready or blocking questions unanswered; 24-hour deadline | Discuss, approve current digest if questions empty, cancel |
| `discussing_plan` | One bounded planner response; valid reply → new version awaiting approval | Cancel; approval and second concurrent discussion rejected |
| `queued` | Explicit plan approval accepted; proceeds to implementation | Cancel before next operation |
| `implementing` | Generate application and unit tests | Cancel after current bounded activity |
| `verifying` | Preflight/tests or exact-candidate tests/reviews | Cancel after current bounded activity |
| `repairing` | At most two repair attempts shared across implementation/test repairs | Cancel after current bounded activity |
| `testing` | Independent acceptance test author | Cancel after current bounded activity |
| `publishing` | Recheck freshness/policy/evidence and create or reconcile branch/PR | No cancellation during external write; no merge |
| `pr_opened` | Terminal product success: PR created | Follow GitHub CI and human review/manual merge |
| `needs_attention` | Terminal live stop, actionable event/evidence retained | Diagnose; create a new run when resolved |
| `cancelling` | Waiting for bounded activity boundary | No further stage begins |
| `cancelled` | Terminal stop; completed side effects are not undone | New run if needed |
| `expired` | Terminal approval deadline elapsed | New run with fresh plan |

`ready_for_review` and `reviewed` are simulation states, not live human-merge states.
Simulation supports in-place `revise` and a seven-day inactivity timeout; its `needs_attention`
state can be revised/cancelled. Live runs instead close on `needs_attention` and require a
new run. The proposed enterprise `Merged`, `Awaiting merge`, `Superseded`, and separate
`Awaiting clarification` states are not implemented. Blocking live questions currently use
`awaiting_plan_approval` plus a questions list and a server-side approval prohibition.

Execution allowance: seven calls including initial planning and two possible repairs.
Discussion allowance: three additional calls, charged before dispatch. A transport failure
can leave an unresolved reservation; it is not proof the provider billed zero or that work
is still running. Neither allowance is a dollar-denominated billing limit.

## Corrections made during this audit

1. Updated the real Temporal test suite for discussion-based clarification instead of the
   obsolete terminal-blocker behavior. Added restart/replay after discussion and fresh approval.
2. Retained completed sibling-review evidence when another review activity errors. Publication
   still fails. The changed workflow path uses a Temporal patch marker for history compatibility.
3. Invalid implementation output now returns safe failure information and completed usage;
   the workflow stops before preflight. Invalid/incomplete reviews retain usage and explicit
   `inconclusive` evidence. Provider transport failures remain potentially billable/ambiguous.
4. The final evidence gate independently rejects blocking findings and nonzero failed, errored,
   or skipped test counts even if a result says `passed`.
5. The dashboard distinguishes inconclusive evidence visually and explains unresolved calls on
   stopped runs; total completed/reserved counts include discussion and outstanding reservations.
6. Corrected stale README, requirements, implementation-plan and live-pilot status descriptions.

## Verification performed

- `uv run pytest -q`: 144 tests passed; one existing Starlette TestClient deprecation warning.
- `uv run ruff check .`: passed.
- `scripts/check_live_workflows.py`: actual temporary Temporal server, fixture external activities.
  Passed success, stale/deduplicated approvals, failed review and stale ticket, invalid implementation
  usage, review outage with sibling evidence, cancellation, invalid planner/test output, blocking
  question resolution, acceptance repair, repair exhaustion, independent test-lint routing, and
  worker replacement after a discussion without duplicate publication or budget charge.
- `scripts/check_workflows.py`: actual temporary Temporal server; simulation success, repair,
  failed/empty checks, budget exhaustion, requirement invalidation, cancellation and worker replay passed.
- `scripts/smoke.py`: actual deployed API + Temporal + PostgreSQL, fixture-only runs. Success,
  repair, blocked/empty evidence, budget gate, duplicate-create conflict and stale approval,
  requirement invalidation and in-flight cancellation passed.
- `scripts/check_sandbox.py`: actual Docker sandbox verified non-root execution, no credentials
  or Docker socket, read-only root, blocked outbound network, deliberate failing test rejection,
  and baseline execution through the deployed broker. No remaining running labeled sandbox was observed.
- Dashboard: production build and browser tests, including the new inconclusive/unconfirmed-call case.
  Final observed count is recorded in the deployment validation below.
- Previously observed live evidence: PR #2 (50 unit/acceptance + four baseline tests, two reviews,
  two GitHub checks), and discussion validation producing version 2 then cancelled before implementation.
  These do not prove all future generated changes or a second model provider will succeed.

Local test logs: `.artifacts/diagnostics/audit-*.log` (ignored local artifacts).

## Remaining gates and priorities

### Before unattended or broader pilot operation

- **Dispatch recovery:** reservation in PostgreSQL and Temporal workflow start are separate writes.
  Ambiguous dispatch or process death can strand the single-live-run slot. Implement a durable outbox,
  reconciliation and controlled operator recovery before promising unattended availability. Do not
  clear a slot merely because a request timed out: the workflow may actually have started.
- **Recovery:** validate backups and restoration of Temporal history, projections and required artifacts;
  add orphan sandbox/image reconciliation after host/worker crashes. Normal cleanup is tested, crash
  cleanup is not. Heartbeat readiness can remain cached for up to 45 seconds after a worker stops.
- **Repeatable onboarding:** merging the current feature changes the pinned tree, intentionally blocking
  the next live run until re-onboarding. Introduce explicit profile approval/versioning and a second repo.
- **Source control:** platform source is currently untracked in its local Git repository. Establish a
  reviewed initial commit and remote backup/release process; this audit did not silently commit all files.
- **Machine capacity:** roughly 3.6 GiB free space was observed before final rebuild. Previous Docker
  failures were caused by disk exhaustion. Monitor available space and bound cache/artifact growth.

### Before enterprise/public release

Authenticated identity/RBAC, GitHub App credentials, tenant isolation, short-lived capabilities,
stronger execution isolation, tamper-resistant evidence outside candidate execution, CI source/head
verification, expected-head final authorization/merge if retained in scope, Plane integration,
retention/deletion policy, tested recovery targets, security review and representative workload evaluation.
The controller holds a powerful GitHub token and Docker access. Repository tests receive neither;
this separation does not establish hostile multi-tenant safety. Diagnostics have retention limits,
but general run/artifact retention and recovery are not complete.

## Recommended next delivery

Complete durable dispatch/recovery and source-control baseline, then profile-based onboarding and a
second pilot. Add ticket-provider and merge-service milestones explicitly. Preserve the current PR-only
boundary until those gates are implemented and verified; avoid expanding multiple trust boundaries at once.

## Deployment validation

Model-selection review follow-up (2026-12-02): fixed malformed catalog values that
could raise `TypeError` and terminate worker readiness instead of returning a safe
configuration error. Added malformed-input readiness tests and verified all five roles
route through their frozen model configuration with separate provider credentials.
The latest run passed **159 backend tests**, **13 browser tests**, Ruff, production
build/type checks, and the real Temporal live-workflow fixture suite. The corrected
live worker was rebuilt and deployed; its catalog endpoint reports ready with the saved
profile intact. No paid generation was performed. Available disk space is now about
3.1 GiB; capacity remains an operational constraint. Earlier counts below are historical.

Final dashboard result: **11 browser tests passed**, including build/type checking.
The live worker and dashboard were rebuilt and recreated after all checks passed.
The deployed worker source contains the review-evidence retention and inconclusive-review
fixes. `/v1/health` returned `ok`, live readiness returned `true`, and merge remained disabled.
No active live run was interrupted. PR #2 was not modified or merged. This audit did not
create a paid run or claim completion of the remaining enterprise roadmap.

# Pre-implementation Architecture Review

Historical pre-implementation review. For current runtime findings and evidence, see [project-audit.md](project-audit.md).

Date: 2026-12-02
Scope: README, requirements, technical design, implementation plan, and pilot assessment.
Evidence: Local files and repository status; no application source or deployment manifests exist in this project yet.
Verdict: Offline scaffolding can proceed. Live execution and merge remain blocked on the implementation gates below. No claim of perfect or production-ready software is made.

## Findings

Severity: P1 = could permit unauthorized action, false verification, or incorrect lifecycle outcome; P2 = functional/reliability issue or development blocker. All items below have a design correction, not an implemented/tested fix.

| ID | Priority | Finding and consequence | Design correction | Required validation |
|---|---|---|---|---|
| R01 | P2 | Proposed Python package `platform` shadows a standard-library module and can break dependency imports. | Rename to `sdlc_platform`. | Fresh environment can import stdlib `platform` and application package independently. |
| R02 | P2 | Loopback-only services cannot receive GitHub's external webhook deliveries. Workflow progress could remain stale indefinitely. | Default to authenticated polling/reconciliation locally; optional restricted HTTPS webhook ingress. | Real remote change is observed within configured polling interval; webhook path verified separately if enabled. |
| R03 | P1 | Agent context and arbitrary repository commands were not explicitly separate. A test/install script could steal a capability and invoke tools as the agent. | Separate trusted loop from command sandbox; no gateway tokens in repository processes; per-attempt capabilities. | Malicious fixture cannot read credentials or reuse expired/superseded capabilities. |
| R04 | P1 | Trusted report publishing alone does not establish that required tests actually ran. Candidate-written reports or empty collection could falsely pass. | Capture execution metadata independently; reconcile suite inventory and test counts; protect acceptance tests. | Forged reports, zero tests, skips, OOM, timeout, and abnormal termination all fail the required gate. |
| R05 | P1 | Queue admission was described but freshness/cancellation while waiting was not specified. Stale authorized work could merge later. | Monitor/invalidate queued work and test required final gates; unsupported queue enforcement blocks eligibility. | Requirement/head/review change or cancellation while queued prevents merge when still revocable; completed-race outcome is accurately reported. |
| R06 | P2 | Ticket update failure after merge could be mistaken for failure of the merge activity and repeat operations. | Separate merge outcome from ticket-sync outcome; idempotent retry. | Plane outage after successful merge retains `Merged` and later synchronizes exactly once logically. |
| R07 | P1 | Concurrent reviewers could independently reserve the same remaining budget; timeouts could release funds while calls continue. | Atomic run/org reservations; retain unknown-outcome reservations. | Concurrent calls cannot exceed admitted local budget; timed-out calls cannot create free budget for repeated full-limit calls. |
| R08 | P2 | API validation against a lagging read model could accept stale approvals or duplicate actions without clear results. | Workflow revalidates every command; expose applied/rejected outcomes; bind idempotency key to payload. | Stale projection, different payload with same key, duplicate outbox delivery, and late command cannot advance invalid state. |
| R09 | P1 | File/proxy operations could escape the intended repository or reach privileged network destinations despite high-level scopes. | Canonical path and archive validation, symlink checks, redirect/destination restrictions; explicit submodule/LFS policy. | Traversal/archive/symlink fixtures and internal-address proxy attempts are rejected. |
| R10 | P2 | Retrying a timed-out sandbox launch can overlap an old still-running attempt. | Reconcile logical execution IDs, fence attempts, confirm termination before replacement. | Crash/timeout after successful launch produces no duplicate active execution and no stale artifact acceptance. |

## Remaining validation gates

1. Pin and start compatible ARM64 Compose components within measured resource limits.
2. Verify selected Plane CE release API/authentication and supported dependencies.
3. Verify actual GitHub permissions, branch protections, check-source identity, merge strategy, and pipeline triggers in a disposable repo.
4. Prove local sandbox network/credential/file isolation; document Docker Desktop shared-host residual risk.
5. Select model/provider/data-policy settings and execution budgets before real source disclosure.
6. Run pilot repository baselines in clean isolated environments. Existing source/tests are not evidence of passing checks.
7. Populate the acceptance matrix with test results and restore evidence before claiming POC completion.

## Architectural limits retained explicitly

- GitHub merge, Plane requirements, and local workflow state do not share a distributed transaction. Check freshness immediately before merge, invalidate on observed changes, and record the observation boundary. Do not claim atomicity across these services.
- Expected-head checks protect the PR head, not the target base. Branch protections/merge integration checks must address the base.
- Agents may share blind spots; multiple agents do not replace independent executable tests and human review.
- Docker Compose supplies deployment packaging, not hostile-tenant sandbox isolation or high availability.
- PostgreSQL role/schema separation in one instance is not separate-host failure isolation.
- Automated checks and signed evidence cannot prove the absence of defects.

## Validation performed for this review

Read the current documentation; reconciled scope and corrected the defects above. Checked Markdown local links, heading structure, and fenced blocks after editing. No runtime tests were possible because application code and deployment manifests have not been created. No pilot files, credentials, remote repositories, or deployments were changed.

Before closing a finding, replace the design-only status with the implementing commit and test/evidence reference. Retain failed or inconclusive outcomes rather than treating document edits as verified fixes.

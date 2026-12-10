# Product stability review — December 10, 2026

Scope: current `main` at `59e29f9`, followed by fixes on `codex/product-stability-review`. No paid model calls or real repository changes were used in validation.

## Findings and fixes

| Priority | Finding | Resolution |
| --- | --- | --- |
| High | Execution evaluations could infer passing tests from matching source text without executing it. | Separate static-fixture evidence from execution evidence; unexecuted live suites cannot pass promotion gates. |
| High | A direct-run reservation could survive a failed or ambiguous Temporal start without a durable dispatch intent. | Atomically persist reservation, queued snapshot and frozen request; reconcile the original Temporal ID under a leased outbox. |
| High | Custom provider DNS validation did not bind the actual HTTP connection to the validated IP. | Use a dedicated IP-pinned transport with original TLS hostname and Host header; disable environment proxies and redirects. |
| Medium | Backlog listing silently stopped at 200 records. | Repository-scoped cursor pagination, total counts, server-side search and direct ticket lookup; preserve loaded pages during polling. |
| Medium | Generic approval labels and system-health scope could misrepresent configured auto-approval. | Show the frozen run policy and apply selected-repository scope to operations checks. |
| Medium | Unpriced model costs could distort economic comparisons. | Unknown prices and unsplit total-token usage remain unknown; exclude them from cost-based Pareto ranking. |
| Medium | The real Temporal regression script still asserted the old two-repair limit. | Assert the current bounded three-repair workflow behavior; run deterministic Temporal integration checks in CI. |

## Technical review conclusions

- Approval and merge controls remain in their existing workflow boundaries. This change does not authorize new paid calls or enable automatic merge.
- Dispatch retries preserve the original input, model selection and workflow ID. An unavailable Temporal connection retains the reservation. A changed repository profile blocks the unstarted request and releases its slot. A workflow identity conflict requires operator investigation and retains the reservation; the application must not guess whether it is safe to start again.
- SQL query values are parameterized. Pagination cursors are bound to repository and search filters. Ticket deep links enforce repository scope and include delivery/readiness projections.
- Custom endpoint transport preserves certificate verification. Local endpoint support is deliberate operator configuration, not permission to expose this single-owner control plane publicly.
- The database migration is additive (schema 17). Existing runs, tickets and approvals are not rewritten.

## Validation

Measured local results:

- 548 PostgreSQL-backed pytest tests passed, zero skips; 100% statement coverage across 7,369 statements in 75 modules.
- 179 desktop/mobile Playwright tests passed. One desktop-only geometry test is intentionally excluded in the mobile project.
- Ten Temporal/integration scripts passed (33 named checks), including the direct dispatch outbox and Python/Node full journeys with deterministic providers.
- Python and Node real Docker sandbox checks passed, including no network, non-root execution, failed/skipped/empty-test rejection and cleanup.
- All 66 dry-run evaluation fixtures passed static gates. Execution metrics remain NOT RUN without sandbox evidence.
- Ruff lint/format, npm audit (zero vulnerabilities), and repository secret scan passed.
- Local deployment was rebuilt; all six long-running Compose services were healthy and `scripts/doctor.py` passed 19/19 checks after storage recovery.

An additional review moved the disabled-live-mode check ahead of all direct-run lookup/replay paths and records blocked/conflicting dispatch reasons in the visible run timeline. The mobile retry navigation test now targets the detail heading explicitly rather than an ambiguous duplicate title.

Fixture tests prove defined behavior and regressions; they do not prove real model quality. Statement coverage is not a security certification. The local host must remain above the 2 GiB storage gate; 5 GiB is the preferred operating margin.

## Remaining product boundaries

This is a single-owner/operator product, not a multi-tenant SaaS service. Client-facing deployment still needs tenant isolation, individual identity/SSO and RBAC, backup/restore drills, deployment-specific network policy, and operational alerting. Real stakeholder pilots are needed to measure requirement ambiguity, change handling, task success and operating cost. Paid model benchmarks and optional stack runtime validation should be scheduled separately with explicit budgets and suitable hosts. Token estimates are not billing records; optional embedding usage needs separate billing reconciliation.


## Storage and environment cleanup

The rebuild temporarily reduced host free space below the run gate. Recovery removed disposable package/download/editor caches, superseded build cache, a cached PostgreSQL 16 Alpine image unused by any container, and completed-test SDK files. Ordinary NuGet package cache entries were removed and will be restored by the next .NET restore; the MCP tool package was retained. PostgreSQL/Temporal data, named volumes, user repositories, secrets and browser profiles were preserved. Docker free-block trimming was performed after pruning. The remaining capacity is above the 2 GiB blocker but below the preferred 5 GiB operating margin.

Disposable integration-test databases, role and port-forwarding container were removed after validation. No test tables were truncated in the application database.

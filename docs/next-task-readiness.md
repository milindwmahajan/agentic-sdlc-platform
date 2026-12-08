# New task readiness — 2026-12-03

Preflight confirmed the deployed API, PostgreSQL, Temporal and live runner are ready.
GitHub main still matches the approved pilot tree. PR #2 remains open and unmerged.
The open-issues query returned no actual task issues (only the existing pull request).
No new paid run, ticket, pull request or merge was performed during this check.

## Blocking finding

Repository compatibility alone does not establish task compatibility. The worker currently
injects `templates/task_documentation.py` for every live task. This trusted test contract
asserts the earlier POST /tasks feature, including its OpenAPI, README and capacity rules.
The shared model context and test-author prompt also carry that feature's specific rules.
An unrelated feature against the current starter could fail for unrelated requirements.

Before claiming support for a second distinct task, select task-specific contracts
explicitly and bind that selection to the approved run. Preserve the existing contract
for its original requirement and existing runs; do not globally delete checks to make a
different feature pass. Add a test proving an unrelated task does not receive POST /tasks
requirements and another proving the original task still receives its trusted checks.
Then create a concrete issue, validate baseline tests and run the full workflow.

This narrows earlier descriptions of support: the existing end-to-end validation proves
one feature in one repository, not arbitrary small Python tasks.

## Capacity

Host free space was approximately 906 MiB at preflight, down from 3.1 GiB during the
previous review. Disposable Docker build cache cleanup was initiated; database volumes,
repository files, credentials, and application containers were not targeted for deletion.

## Implemented correction

The controller now assigns a versioned task verification contract before planning.
`create-task-v1` is selected only for the exact original acceptance-criteria list;
other requirements use `python-feature-v1`. Historical contexts without a contract
retain the legacy checks. This is deterministic routing, not semantic interpretation:
modified criteria do not inherit the original trusted oracle automatically.

The generic path omits the previous feature's response/concurrency guidance and injected
POST /tasks documentation tests, and instructs the independent test author to cover
all supplied criteria. Existing regression tests, immutable test protections, lint,
independent reviews and publication gates remain required. The contract is displayed
with the plan and included in its approval digest; changing it invalidates approval.

Validation before deployment: 163 backend tests, 13 browser tests, Ruff and production
build/type checks passed. Real Temporal fixture checks, including replay, also passed.
New tests cover legacy preservation, generic test authoring/context isolation, exact
contract routing, and approval-digest binding. Free disk space after cleanup and build
was 6.2 GiB.

## New live validation

Selected task: read-only GET /version exposing the existing app.version, with unit,
independent acceptance, regression, OpenAPI and README checks. PR #2 remains untouched.
GitHub issue creation returned HTTP 403 with the existing token; Chrome automation was
unavailable. The run therefore uses the supported manual-requirement intake and does
not constitute ticket-import validation. No token permissions were expanded.

Run: `live-62d6f796-a3d6-5810-a54f-cd29e276572f`. Final outcome is recorded below.

### Confirmed result

The product published [PR #3](https://github.com/example/task-tracker-pilot/pull/3)
for GET /version. GitHub confirmed its head is
`2a39c4668b79249978d07e4a624af3739dc1ce29`, matching all verification evidence.
The run completed five model calls, zero repairs and 37,563 recorded total tokens.
No currency cost is inferred from token counts.

Lint passed; 12 collected tests passed (four baseline, four implementation tests and
four independent acceptance tests). The unchanged four-test baseline also passed in
the separate regression execution. These counts are not 16 distinct tests.
Both independent code and security reviews passed with no blocking findings. Their
non-blocking advisories remain visible, including README layout wording and future
public-deployment/version-disclosure considerations.

Inspection confirmed the endpoint reads app.version directly and changes are limited
to README, the existing application module and two new test files. No POST /tasks
feature or its trusted documentation template was injected. PR #3 is open and unmerged;
PR #2 remains untouched. The deployed API and backing services report healthy.

GitHub checks and commit-status API reads both returned HTTP 403. Therefore remote
CI is **not verified** by this session, despite passing local verification. Check CI
and perform human review in GitHub before merging. This run proves a second distinct
feature through manual requirement intake to PR publication in the same pinned pilot;
it does not establish ticket-trigger automation, another repository, or another stack.

# Product workflow and delivery boundaries

Updated 2026-12-03. This describes the intended user experience and distinguishes
implemented behavior from the remaining product work. The user should not have to
maintain code-tree hashes or manually coordinate agent state.

## Milestone 2 Backlog workspace — implemented

Product owners can author and clarify tickets in a PostgreSQL-backed Backlog workspace.
Optional, explicitly paid AI drafting reads repository context and existing issues through
the configured planner adapter; manual editing remains available without model calls.
Ticket approval records a revision and digest. Editing creates a new revision and clears
approval. Readiness failures and unresolved questions prevent approval and handoff.

An approved revision can publish through the GitHub provider or enter the SDLC intake queue
directly. GitHub 403 responses preserve the approved ticket and permit direct handoff. Duplicate
publication requests use one persistent job; ambiguous writes require read-only reconciliation.
Direct runs carry backlog item/revision traceability, wait for human plan approval and use manual
merge. Ticket approval, plan approval and merge are separate decisions. See
[Backlog workspace](backlog-workspace.md) for lifecycle, recovery and operational boundaries.

## Milestone 1 intake — implemented

The configured GitHub repository can be browsed from the dashboard. Deterministic readiness
checks require a title, requirement summary and explicit acceptance criteria; a copyable
Markdown template explains the format. Starting from the picker re-fetches the selected
version before queueing. The default is manual intake. Opt-in polling or authenticated
webhooks can queue planning only for open, ready tickets with the configured label.

PostgreSQL provides the webhook inbox, ticket-version uniqueness, leased dispatch intents,
configuration revisions and reconciliation across worker restarts. All ticket-created runs
stop for human plan approval and force manual merge. No webhook or poll approves a plan.
GitHub is read live; Linear/Jira normalize signed events and rely on received snapshots.
They do not yet provide API refresh or live-account-tested connectors. See
[ticket intake](ticket-intake.md) for configuration, security boundaries and operational limits.

## User journey

1. Connect a repository and ticket provider. An administrator approves execution policy,
   credentials, supported runtime, protected files, budgets and required checks.
2. Select a ready ticket, or opt into ready-label intake. Planning reads current main, validates eligibility, and runs its
   existing tests. A broken baseline is explained before paid development starts.
3. Review the plan, answer questions and approve its exact scope and starting commit.
4. Follow development, independent tests, reviews, costs and failures in one dashboard.
5. Review and manually merge the resulting PR. CI requirements apply to the current PR head.
6. Subsequent tasks use current main automatically; normal source merges do not require
   editing platform configuration.

## Concurrent changes and conflict recovery

Always using latest main at intake does not eliminate conflicts: two active branches
can start from the same commit. A fixed per-run baseline is necessary for traceability.

The implemented controller checks freshness before planning, implementation, sealing
and publication. If main changes, it stops and requests a fresh run. This is safe but
does not yet provide the complete product recovery experience. Published PRs can also
become stale after publication; the current controller does not subscribe to merge events.

Required product behavior: GitHub events identify affected runs/PRs; the dashboard shows
"Base changed" or "Conflict" and offers "Update and reverify". A recovery attempt captures
the new base and old candidate, resolves integration in an isolated workspace, preserves
both features, and records a new candidate. All changed-candidate test/review evidence and
approvals are invalidated. Ambiguous business decisions go back to the user. Publication
uses expected-head comparison and never force-overwrites someone else's updates. Merge
authorization remains separately governed. Webhook deduplication and reconciliation are
required because events can be duplicated or missed.

PR #2 demonstrates this gap: PR #3 merged into the same files while #2 remained open.
Automatic latest-main validation helps new runs; it does not retroactively resolve #2.

## Latest-main validation implemented now

The configured Python repository uses `latest_validated` baseline mode. Its policy tree
is a reference for execution-sensitive files, not a fixed permitted application version.
Source changes under src/task_tracker, new test modules and Markdown documentation may
advance automatically. Dependency manifests, CI, container configuration, test hooks,
original trusted tests and other unapproved path changes require operator review.
The worker loads a single exact commit, verifies manifest hashes and runs current-main
tests in the existing isolated environment before generating a plan. Those current files
become the immutable regression baseline for that run. Candidate checks must preserve
the observed test counts and collected modules, not merely the original four-test floor.

This remains one configured Python execution profile. It is not general repository
onboarding, automatic dependency upgrades, conflict resolution or enterprise isolation.

## Product work still required

- Repository onboarding and policy-review UI, additional repository/runtime adapters.
- GitHub App integration with explicit ticket, CI and merge permissions.
- Broader standalone-run recovery and tested backup/restore; ticket intake dispatch/reconciliation is implemented.
- PR freshness tracking and the update-and-reverify workflow above; signed ticket webhook intake is implemented.
- Authenticated actors, authorization and approval separation; tenant isolation.
- Budget enforcement, actionable diagnostics and evaluation of generated-code quality.

## Configurable merge policy — requested product behavior

Status: guarded merge controls are implemented for the configured repository; see
[merge policy](merge-policy.md) for tested behavior, prerequisites and limitations.
The earlier assisted PR #2 merge is not evidence of a live autonomous merge.

Repository administrators choose a default of manual review or guarded automatic merge.
Each run snapshots that policy with its plan; a user can require manual review for an
individual run. A per-run setting cannot relax organization/repository constraints.
Enabling automatic merge on an already approved manual run requires new authorization.

The existing independent code and security reviewers assess the exact candidate, requirement, changed files
and evidence. It returns findings and a recommendation, without credentials to merge.
A deterministic merge controller checks required tests, reviews, GitHub CI, head/base
freshness, policy authorization and branch protections before performing the write.
An AI recommendation is not a human GitHub approval and cannot satisfy or bypass a
repository rule requiring a human reviewer. Prefer a merge queue when integration with
concurrent branches must be verified; bind checks to the candidate/base combination.

Any head/base change invalidates affected reviews and merge authorization. Expected-head
checks fence the merge request; duplicate requests and ambiguous responses require
reconciliation before retry. Never force-push, disable branch rules or lower checks to
make an automatic merge succeed. Stop on conflicts, failed or missing CI, inconclusive
reviews, revoked policy or unavailable credentials, with actionable dashboard state.

Dashboard states should distinguish awaiting final review, awaiting GitHub checks,
awaiting human approval, eligible to merge, merging, merged, and blocked/needs attention.
Show who authorized the policy, candidate/base SHAs, decision evidence and merge outcome.
Post-merge pipeline monitoring can report failures when integrated; a successful merge
is not a deployment success claim. Reverting creates a separately governed change and
must not be silently triggered without an explicit rollback policy.

Acceptance should be based on complete user journeys and failure recovery, not merely
successful agent calls. For example: merge one feature, start another without editing
configuration, preserve all existing tests, and recover clearly from a concurrent merge.

## Deployment evidence — 2026-12-03

PR #3 was merged by the user. The deployed preparation activity accepted real main
`35e1251131851f56a83da8425036929fe16b3b10` automatically, retaining the original policy
reference. Lint passed, all 12 current-main tests passed, and the separate regression
execution passed the same 12 tests. The preparation activity used a fixture planner
to avoid billing; repository access, policy validation and Docker execution were real.
This validates onboarding, not another paid development run.

Regression staging now preserves repository layout, original test files and fixtures,
while supplying candidate source/docs. This fixes repository-relative documentation
tests after a feature merge. Candidate evidence is checked against observed baseline
counts and module identities. Real Docker checks also passed credential/socket exclusion,
non-root/read-only/network isolation and intentional failing-test rejection. The Temporal
fixture workflow suite passed. No existing PR was updated or merged by this change.

The final unit suite passed 180 tests and Ruff passed. Coverage includes changed/missing
manifests, protected policy edits, symlinks, truncated trees, removed trusted tests,
expanded regression suites, and a concurrent merge stopping before model generation.
PR #2 remains conflicted; latest-main intake does not resolve existing PR conflicts.

### Subsequent assisted PR #2 resolution and merge

The user explicitly authorized resolving and merging PR #2. The coding session combined
its task creation feature with current-main's separate version endpoint and retained all
tests and both README examples. New merge candidate
`9a76f7ac8425c08831fcf87ea5eb0b38b3792b57` passed lint, 58 collected tests, the separate
12-test current-main regression suite, and two fresh independent model reviews with no
blocking findings. The old workflow's evidence was not rewritten or reused as approval
for this new candidate. PR description distinguishes original history from this recovery.

The signed-in GitHub page showed both new CI checks passing. Main/head freshness was
rechecked and the merge API was fenced with the reviewed head SHA. GitHub confirmed
merge commit `33c9f43f35c86b5fc58cafa865c3b1d192a4c2e7`, and the browser confirmed Merged.
This was an explicitly authorized assisted merge, not product auto-merge functionality.
Two paid model review calls were made for this recovery. Local evidence is retained under
the ignored `.artifacts/pr2-resolution/` directory. Post-merge deployment success is not claimed.

After the merge, the deployed worker automatically accepted the new main without a
profile edit. Lint and all 58 current-main tests passed, including a separate execution
of all 58 as the regression suite. Both task creation and version endpoints were present.

## Verification and stalled repairs

After a repair, the worker reruns lint preflight. A newly built, approved Python sandbox can
recheck a single failed test suite first. Older sandbox images and other supported stacks use the
full check. The worker stops paid repair when the same lint findings recur on unchanged affected
files or the same named test failures recur with the whole candidate unchanged. Open the run's
verification failures to inspect the blocker. A focused pass still requires full verification
before advancing, and publication still requires full checks and independent reviews on the
sealed candidate.

## After PR publication: reconciliation and recovery

The product continues observing GitHub after a workflow finishes. Refresh PR Status costs no model
tokens and shows clean, behind-base, conflicted, merged (with merge SHA/time), closed-unmerged, or
mergeability-pending status. The background worker scans open PR records on a roughly one-minute cadence.

For stale/conflicted platform PRs, the owner confirms **Update Against Latest main & Reverify**. A
new linked run validates main before paid planning, shows a fresh plan for human approval, and integrates
the previous verified diff into current main. Old evidence and approval do not carry over. The isolated
pipeline reruns tests plus independent code/security reviews and updates the same PR only under an exact
remote-head lease. Human commits cause refusal. The owner still reviews GitHub checks and merges manually.
Historical runs keep historical evidence; follow the recovery run for replacement evidence.

See [PR lifecycle and recovery](pr-lifecycle.md) for the state contract, retry boundaries and API details.

## Select and onboard a repository

Use **Repositories → Onboard repository → Save repository draft → Run Preflight Check**. The doctor
checks GitHub/branch access, required reads, optional capabilities, command/path policy and the existing
baseline in the offline non-root runtime. It spends no model tokens. A compatible passing profile becomes
`ready`; a failing profile shows its diagnostic result. Read-only checks do not prove token write scopes.

Choose a ready **Active repository** before authoring backlog, browsing issues, configuring label intake
or starting a live run. Selection is per tab. Each repository has its own intake configuration and active
run reservation; different repositories can progress concurrently. Requests freeze profile revisions,
and subsequent edits/disablement stop work at execution boundaries. Editing requires preflight again.
Ticket approval, fresh plan approval and manual merge remain separate decisions.

The existing pilot/history is migrated intact. New repositories need access through the configured
server-side GitHub token and dependencies supported by the installed trusted runtime. Unsupported
layouts/dependencies fail before paid work. See [repository onboarding](repository-onboarding.md) for the
API, safety constraints, capability interpretation and local single-owner boundaries.

## Milestone 5: context and operations (current behavior)

New registered-repository runs retrieve commit-bound documentation and Python symbol context from PostgreSQL
with pgvector. Baseline source and uncommitted workspace changes remain distinct; independent reviews use
the sealed candidate SHA and include every changed file. Retrieval cannot authorize code changes or bypass
plan approval, verification, independent review, protected paths or manual merge.

Open **System health** to inspect database/vector/schema, Temporal, workers, sandbox and disk. Run
`uv run python scripts/doctor.py` on the host before startup/upgrades. Low disk blocks new verification below
2 GiB; cleanup failures are recorded rather than silently discarded. Optional paid embedding reranking is
disabled by default. See [Quickstart](../QUICKSTART.md), [Architecture](../ARCHITECTURE.md) and
[Operations](operations-and-context.md) for the current implementation and explicit production boundaries.

## Delivery Board (current)

Open **Delivery Board** to follow the selected repository's backlog and live run attempts.
Run snapshots refresh about every two seconds; backlog snapshots refresh every three seconds.
The board is a read-only projection, not a second workflow engine. It cannot drag work past
approval, verification or merge gates. Click a run card for recorded transition messages and
then **Open run, approvals & evidence** to act. Click a backlog card to open its ticket editor.

Columns cover Backlog, Ready, Planning, Awaiting Approval, Development, Verification & Review,
PR Ready and Done (confirmed merge). Needs-attention runs remain in their last known stage
with a red blocker badge; cancelled/expired/closed-unmerged attempts are kept separately.
Activity messages, repair attempt, time since the latest event and a next action appear on cards.
Select a run card to follow it: the enabled follow option scrolls horizontally to its new stage.
Turn this option off to browse other columns without automatic scrolling. Long activity previews are
shortened on cards; the full message remains in the history.
Stage/activity changes briefly highlight the affected card; reduced-motion preferences are respected.
Fast transitions between polls may not visibly occupy each column, but remain in the event history.

One card represents each run attempt. A linked ticket's current revision is suppressed once its
run appears; earlier attempts remain accessible. Published GitHub tickets are linked by issue URL.
This board uses the existing API's retained snapshots; it is not a full external Jira/Linear backlog,
a sprint planning tool, a delivery-duration metric or a deployment confirmation.

For a video: choose **Simulations · no paid calls**, use **Create simulation for demo**, choose
success or repair, create it, and return to the board. Open the run at Awaiting Approval to approve
the simulated plan, then return to watch progress. Acknowledging the simulated review moves it to
**Demo Complete**, never Done/Merged. Simulations are workspace-wide and clearly labelled. No live
models, GitHub writes or automatic human approvals are used to stage a demonstration.

On disconnection the board marks data stale. Green/amber/red/gray System Health cards separately
show healthy, warning, unavailable/blocked and unknown states; a failed refresh invalidates the
previous green indicators. Low physical host disk space still blocks builds and live verification.

### Board navigation and reading details

Use the stage buttons or arrow controls above the board to navigate horizontally. **Hide empty stages**
shows only columns with matching items. Column titles stay fixed while their ticket lists scroll.
Click a card for full text in the side history panel (below the board on small screens); Escape closes
history and restores focus. Compact card previews never replace the underlying recorded evidence.

## Repository-scoped board, inline gates and analytics

The board now reads `/v1/board?scope=active` and defaults to the Active Repository for both
runs and backlog items. All repositories is an explicit operator-wide view, not a tenant permission
boundary. New simulations retain their selected repository; legacy simulations without a repository
belong to the original pilot. Read-only board snapshots are limited to 1,000 with a partial-data warning.

**Hide superseded / older stopped attempts** is checked by default. It hides needs-attention,
cancelled or expired attempts only when the last recorded event is over 24 hours old, an explicit
recovery run exists, or a newer attempt references the same ticket and approved revision. The exact
hidden count is shown; uncheck to reveal them. Undated attempts stay visible. No records are deleted.

The drawer supports ticket handoff, plan approval and simulated-review acknowledgement without
leaving the board. Ticket handoff requires revision-bound paid-planning acknowledgement, approved
revision and readiness checks. Plan approval uses the existing PlanReview component, blocking questions,
plan-digest confirmation, expected revision and idempotent command handling. Authentication/CSRF and
actor attribution remain enforced by the existing endpoints. Changing a ticket revision or plan clears
the matching confirmation. Handoff stops at human plan approval; merge remains manual.

**Analytics** calls `/v1/analytics` with mode (live/simulation), scope (active/all) and window
(7d/30d/all). No provider or GitHub calls are made. It exposes stage counts, closed event-interval
averages/medians, final verification/repair evidence and reported usage per role/provider/model.
The run cohort is selected by its first event, not merge date. Backlog approvals use approval dates;
the stages mix tickets, runs and unique PRs and are not a true conversion percentage funnel.
PRs require retained candidate-bound verification/review evidence to count as verified. Confirmed
merges are deduplicated by PR URL, and never imply deployment. Open or invalid intervals are excluded
from duration statistics; PR wait may include CI or integration work. Missing timestamps, partial
snapshot limits (10,000), retained-evidence limitations and unknown costs are displayed explicitly.

## Product goals, epics and dependency-aware execution

Use **Epics & Queue** to define a goal, success criteria, exclusions and constraints. Manual authoring
requires no model calls. Optional AI generation reads the repository baseline, open GitHub issues and
existing backlog before proposing up to ten tickets, hard dependencies, duplicate notes and a pre-mortem.
Explicit paid acknowledgement is required for each generation; there are at most three refinement rounds
after initial drafting. Answer questions in the refinement field or edit the proposal manually. Failed or
unconfirmed paid operations are not automatically retried.

Review each ticket's acceptance criteria, dependencies and risk mitigations. A pre-mortem records a
possible failure, severity, owner, mitigation and verification method. It is planning evidence, not an
independent security assessment. Resolve questions, save, **Submit breakdown for approval**, check the
review confirmation, and **Approve epic breakdown**. This approval covers the exact proposed ticket scopes
and dependency graph. **Create approved backlog tickets** materializes them once, transactionally, without
starting runs or publishing issues. Implementation-plan approval remains a separate human gate.

Editing an approved epic invalidates its approval. Once tickets have been materialized, the originating
breakdown is frozen: edit individual ticket revisions or create a follow-up epic. Ticket dependency edits
require fresh ticket approval. Each hard dependency references a same-repository ticket and a specific
revision; circular/self/cross-repository links are rejected. A prerequisite is satisfied by a recorded live
`pr_merged` run for that revision, not by ticket approval or PR creation. Changing its revision or archiving
it blocks dependent work until the links are reviewed. GitHub-published backlog tickets retain provenance
and use the same gates; changed issue contents require renewed backlog review.

The execution queue sorts by High/Medium/Low priority, then numeric sequence (lower first), then ID.
Priority is not a dependency. Scheduling edits are audited separately without invalidating requirement
approval. The queue displays readiness and blockers; it is a recommendation queue, not an automatic paid
scheduler. Open an eligible ticket to start explicitly. Direct handoff, external intake and pre-execution
freshness checks enforce dependencies on the backend. Existing per-repository run serialization still
applies. Independent repositories can progress separately; cross-repository dependencies are not supported.

Standalone bug/maintenance tickets remain supported. Historical free-text dependencies are not silently
converted to enforced links; users must review and add structured links in the Backlog editor. Existing
pilot tickets and approvals are preserved. Shared-operator authentication remains the current permission
boundary; this feature does not add individual team roles or multi-tenant authorization.

### Lifecycle workspace and execution queue

The sidebar follows Plan & Intake → Execute & Observe → Platform & Governance. The six-step
journey strip opens the relevant workspace without starting work. Only Workflow runs shows the
selected run's simulation/live banner; backlog and epic records are durable product data.

In Epics & Queue, manual authoring and the optional paid planner are visible choices. **Load sample
epic (no cost)** fills an unsaved local example with three tickets, hard dependencies and risks.
Create the goal, then save its proposed breakdown before submitting it for human review. Loading
or saving the sample never approves tickets, invokes a model, or starts SDLC. Secondary ticket
fields expand under **Edit ticket details**. Execution Waves derive from actual prerequisite depth;
recommended order does not become a hard dependency.

The queue groups Ready to Start, In Progress, Awaiting Ticket Approval, Blocked, then collapsed
Completed / Merged. Each group sorts high/medium/low priority, order, and stable ID. NEXT UP marks
one ready ticket; an unblocked draft instead says Next in Sequence / Approval required. Starting
from the queue requires a revision-bound paid-planning checkbox and the existing backend readiness,
approval, repository and dependency gates. Backlog and board badges use the same server projection.
A failed/stopped run remains inspectable as blocked work rather than appearing actively running.

The owner-requested Pilot correction is reproducible with `scripts/configure_pilot_queue.py`
(read-only preview by default; `--apply` changes only the identified local pilot drafts and schedules).
Pilot 01 retains its merged revision 2. Pilot 02–05 are draft revision 2. Hard edges are 02→01,
03→02, 04→03, 05→01; recommended orders are 10/20/30/40/50. Pilot 05 is not blocked by Pilot 04.
Pilot 02 is the recommended next ticket to review and approve. Migration does not approve or start it.

Backlog lists and board ticket cards retain this same operational ordering, with archived records
last. A fresh draft edit therefore cannot push a lower-priority ticket ahead of the next actionable one.

### Expand details without losing your place

**Epics & Queue** now matches the sidebar and page title. Its two tabs separate **Epic planning**
from **Execution queue**; switching tabs preserves unsaved epic edits. Story and pre-mortem cards
show their title, readiness/dependency or severity summaries, with one editor of each kind open at
a time. New cards open for editing. An unsuccessful epic command reopens editors for correction.
Unanswered story questions, epic questions, approval confirmations and paid AI consent stay visible.
Materializing approved tickets switches to the execution queue; it still starts no SDLC run.

Backlog scope/constraint notes, advanced repository path permissions, completed backlog operations,
successful verification logs and earlier timeline events can be expanded as needed. Current failures,
blocking findings, the latest six timeline events and all health statuses remain visible. Health
troubleshooting instructions are under **Diagnostics & local checks**. Expanding or collapsing a
section does not change data, approve anything or invoke a model.

Materialized epics remain expandable for read-only review: their frozen fields stay disabled, but
story and risk disclosure controls remain usable. Keyboard users can switch tabs with Left/Right,
Home/End and activate disclosure summaries with standard keyboard controls.

### Navigating an epic

Selecting an epic shows its goal, revision, and counts of proposed stories, risks,
and open questions. Section links lead to Overview, Stories, Dependencies, Risks,
and Review & approval. Story cards show requirements and priority/dependency
badges; expand Acceptance criteria to read the checklist without entering edit
mode. Review / edit ticket opens the existing editor. Risk cards separately show
severity, mitigation, verification, and owner. AI generation still requires explicit
paid acknowledgement; ticket-scope approval does not approve an implementation plan.


## Direct-run dispatch recovery

Direct live runs save their frozen input, model selection, request digest, queued snapshot, and repository reservation in one PostgreSQL transaction before starting Temporal. The API attempts immediate dispatch; the ticket watcher retries pending requests under a lease. An ambiguous response retains the same workflow ID and reservation. The reconciler checks that ID and its request digest before acknowledging it. A changed repository profile blocks dispatch and releases the unused reservation; an identity conflict is shown as needs-attention and retains the reservation for operator investigation. Never delete a reservation to bypass an unconfirmed workflow.

Backlog search queries the full repository backlog. The UI exposes the total and a Load older tickets action beyond the first 200 records; status counts refer to loaded tickets. Refresh polling preserves loaded pages and unsaved edits. A direct ticket link loads the ticket even when it is outside the initial page.

Approval labels follow the frozen run policy. System health reports the active repository policy. Manual approval is the default; explicitly configured clear-plan auto-approval must not be described as mandatory human approval.

## Product Owner workspace — project visibility and epic acceptance

Open **Product Owner** in the sidebar. This is a cross-repository portfolio for the
current single-owner/operator deployment, not a new tenant or permission boundary.
Create a project with a business outcome and owner, and assign existing epics. Each
epic belongs to at most one project; unassigned epics and standalone stories remain
visible. Expand **Project hierarchy** to inspect stories, acceptance criteria,
dependencies, the current ticket revision's live run, and confirmed merge status.
Simulations never count as delivered work. **Decisions** opens the existing epic,
ticket or run review screen; viewing an item never starts paid work or grants approval.

**Epic acceptance** records a separate Product Owner decision:

- **Accept and close** requires explicit confirmation of every business success
  criterion, an acceptance summary, and a recorded reason for every unfinished story
  being deferred. Ongoing/unconfirmed runs, queued intake and pending generation or
  publication block closure. Missing materialized stories also block closure.
- **Cancel epic** records why the goal is no longer pursued; it does not mark stories
  delivered. Resolve ongoing work before cancellation.
- **Reopen epic** records a reason and retains the decision history. It does not
  re-approve edited tickets or execution plans.

Closure binds to an evidence snapshot digest. Changed story revisions, run state or
merge evidence require a fresh review. Routine PR poll timestamps do not invalidate
unchanged evidence. Concurrent decisions use a shared PostgreSQL lock; stale submissions
return 409. Closed/cancelled epics block story edits, intake, handoff, publishing,
retry and recovery until reopened. Deferred work stays unfinished rather than being
silently marked complete. An external human can still change or merge a GitHub PR;
epic closure is an application governance decision, not GitHub branch protection.

Projects use compare-and-swap revisions. Epic planning states and their approvals
remain unchanged; a separate delivery lifecycle and actor-attributed audit records
store closure/cancellation/reopening. The overview refreshes every 15 seconds.
Business acceptance is a human assertion, not an automated proof of deployment or
customer value. This first portfolio view has no team RBAC, project-level authorization,
sprint planning, or external Jira/Linear epic synchronization.

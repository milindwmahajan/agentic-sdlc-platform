# Milestone 2 — Product Backlog Workspace

The Backlog workspace is a durable PostgreSQL module for describing, clarifying and
approving tickets before separately authorizing implementation. Open **Backlog** in the
local dashboard. Manual authoring does not require model calls or GitHub Issue write access.

## Lifecycle and approvals

`Draft → Needs Clarification → Ready for Approval → Approved → Published / Sent to SDLC`

Drafts without questions can move directly to Ready for Approval. Archived and Rejected
are explicit dispositions. Editing creates a new revision and returns to Draft or Needs
Clarification, clearing ticket approval and old handoff links. Previous versions remain stored.
The new version needs readiness validation and ticket approval again, including after edits
to a previously published or handed-off item.

The three approvals are distinct:

1. **Ticket approval:** the product owner confirms the requirement, ACs, exclusions,
   dependencies and constraints. PostgreSQL records the approved revision and content digest.
2. **SDLC plan approval:** the existing workflow stops for human approval of the implementation
   approach and candidate baseline. Ticket approval never supplies this approval.
3. **Merge:** remains manual for every backlog-created run.

Unresolved questions and Milestone 1 readiness failures block ticket approval and handoff.
This validates structure and explicit decisions; it does not guarantee business correctness.

## Manual authoring

Choose **New manual ticket**. Enter a title, requirement, acceptance criteria, out of scope,
dependencies and constraints. Save incomplete work as often as needed. Put unresolved business
questions in the dedicated field. Answer them by updating the requirement/criteria and removing
resolved questions. Submit for ticket approval, then explicitly approve that revision.
No provider model is called by these operations.

The workspace displays up to 200 recent items, 50 operation results and 100 sessions. It is
still the local single-owner application, not a production multi-tenant identity system.

## Optional AI Backlog Architect

Open the optional AI drafting panel. Enter an idea and explicitly authorize one paid drafting
request. The credential-bearing worker first reads the configured repository's current baseline,
README/source/endpoints and open GitHub issues. It then uses the saved planner model selection
through the existing provider-neutral Model adapter. Source and ticket content remain untrusted
model context, never instructions granting tools or approval authority.

The response contains 1–5 small ticket drafts. Missing business decisions become concrete
questions. Each generated draft is checked through Milestone 1 readiness; validation findings
keep it unapproved. Select the session, provide answers/refinement instructions, and authorize
another request. There is at most one active request per session, with an initial request plus
at most three clarification rounds. Refinement creates another set of unapproved proposals;
it does not overwrite manually edited or approved tickets. Archive superseded proposals explicitly.
Manual editing remains available after the AI limit is reached.

The AI request ID is persisted with its input digest. Retrying the same request does not create
another paid job; reusing its ID for different input is rejected. A worker reserves the job before
calling the model. Failed or uncertain model requests are never automatically repeated. A crashed
job becomes uncertain after its 15-minute lease; the product owner can continue manually or
explicitly request a remaining clarification round. A failed call may still have incurred usage.
Successful outputs record model usage, repository base SHA and a context digest.

Repository context is bounded by the existing execution profile. Up to 100 open issue summaries
are included in the model context, with a truncation flag if more exist. Duplicate avoidance is
AI assistance, not a guarantee that no semantically equivalent ticket exists.

## Path A — Publish an approved ticket

**Publish approved ticket to GitHub** freezes publication options for `(item ID, approved revision)`.
It queues a durable publication job through the writable TicketProvider boundary. The runtime
needs GitHub **Issues: write**. Read-only API access cannot conclusively prove a fine-grained
token has write access, so the capability starts as **not verified**; a successful write or a
403 updates the observed badge. A 403 can also reflect organization restrictions or rate limits.

A denied publication leaves the ticket approved and intact, shows corrective instructions, and
allows direct SDLC handoff. After correcting permissions, explicitly retry the same publication;
it uses the same job identity. The app does not broaden token permissions automatically.

**Mark Ready for AI** is unchecked by default. Checking it requests the currently configured
trigger label on the issue. If automatic intake is enabled, that label can authorize paid planning.
A missing/unapplied label is reported; it is not silently claimed to have triggered intake.

Issue creation is a single write attempt, with a stable hidden marker containing item/revision.
Before writing, the provider scans existing issues for that marker. Retried UI requests reuse
the PostgreSQL job. Ambiguous network responses or worker crashes never blindly issue another
create request. **Reconcile publication** only searches for the original issue. If none can be
confirmed, the operation stays uncertain for inspection. The platform favors avoiding duplicate
issues over automatic retry after an uncertain write. GitHub has no client idempotency key for
this create operation, so an external actor removing the marker requires operator investigation.

Edits are fenced while publication is pending/running/uncertain. Reconciliation scans at most
1,000 issue records and fails closed beyond that boundary. A successful issue write changes the
item to Published. Creating a new approved revision never edits an already-published GitHub issue.

## Path B — Direct SDLC handoff

**Start SDLC run from approved ticket** needs no GitHub Issue write permission. It atomically
records the approved ticket in the Milestone 1 intake queue and changes the item to Sent to SDLC.
Repeated requests return the same run ID. The internal `backlog` ticket provider carries
`backlog_item_id` and `approved_revision`; these appear on the workflow snapshot and are included
in the external-ticket context bound to plan approval.

The dispatcher waits for the configured execution slot and available model runner. It checks that
the same backlog revision remains approved before planning and at the existing freshness gates.
Editing, archiving or rejecting the source item invalidates further execution under its old approval.
Already-published PRs and already-sent model calls cannot be recalled.

A revision chooses one handoff path: a published revision uses GitHub ticket intake; a directly
handed-off revision cannot subsequently publish a second triggering ticket. A definitive denied
publication may switch to direct handoff. An uncertain publication must first be reconciled.

## Persistence and deployment

Migration 7 adds `backlog_items`, `backlog_versions`, `backlog_sessions`, `backlog_jobs` and
`backlog_requests`. Operations use PostgreSQL transactional locks and expected revision checks.
The existing privileged live worker processes queued AI/publish jobs; no extra container or
credential exposure is introduced. Direct handoff reuses the durable Temporal intake dispatcher.
The local API retains Origin/client-header protection. Public access still requires proper
identity, authorization, network ingress and operational controls outside this milestone.

See [validation and exact file manifest](backlog-validation.md) for evidence and limitations.

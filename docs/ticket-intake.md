# Milestone 1 — Ticket intake, readiness and trigger engine

Implemented locally on 2026-12-03. This is the ticket intake milestone, not an assertion
that the entire application has enterprise authentication, multi-tenancy or arbitrary
repository support. Execution still uses the configured Python repository profile.

## Product behavior

The dashboard's **Ticket intake** workspace provides **Browse Open Issues**, a single-click
issue selection, readiness reasons, the current ticket-version run status, a copyable
Markdown template, recent intake outcomes and **Ticket Intake Configuration**. The live
run form also links to this workspace. Browse and preflight make no model calls.

The default is `manual_only`. Choose a ready issue and **Start planning for selected ticket**
to explicitly authorize planning with the saved model defaults. The selected content digest
is checked against GitHub again. Issue-number starts in the older live form also pass through
this same readiness/dedup pipeline; their canonical requirements and ACs come from the issue,
and they use saved model defaults rather than the standalone form's overrides.

With `auto_plan_on_ready_label`, the user explicitly authorizes paid planning for open tickets
carrying the configured label (default `ready-for-ai`) that pass readiness. This includes
already-labeled tickets discovered on the first poll. Unlabeled ticket creation or edits never
start model work. Edits to an already-labeled ticket that produce a new ready content version
can queue a new plan. Removing a label, closing a ticket, changing intake configuration or
changing its content blocks an undispatched obsolete request. The dispatcher and planner
check authorization again before paid planning; an already-sent model request cannot be recalled.

Every ticket-created run forces **manual merge** and stops at **Awaiting Plan Approval**.
Only the existing human plan-approval command can start implementation. Automatic intake never
issues that command. Existing discussion and plan-version checks remain in force.

## Deterministic readiness

Required: a 3–120 character title, a Markdown `## Requirement` (or `## Requirement Summary`)
section with at least 10 characters, and an explicit list under `## Acceptance Criteria`.
Bullet, numbered and checkbox lists are supported. Use 1–12 criteria, each 5–500 characters.
The current execution profile limits the full body to 4,000 characters. Obvious placeholders,
closed tickets and an unchanged example template fail readiness. `Out of Scope` and
`Constraints` sections are optional and are preserved in the planning context.

The badge is **Ready** or **Needs Acceptance Criteria**; specific reasons also explain missing
summaries, invalid title lengths and other problems. This is a structural preflight, not a
claim that business requirements are complete or correct. The human still owns scope approval.

## Persistence, deduplication and recovery

Migration 6 adds `ticket_config`, `webhook_inbox`, `external_tickets`, `ticket_intakes` and
`ticket_watcher_health`. A signed webhook's receipt, newest normalized ticket and planning
intent commit in one PostgreSQL transaction. The inbox stores provider/delivery identity,
event type, verified-signature status, raw-payload SHA-256 and processing outcome. Raw webhook
bodies and secrets are not stored in the inbox. Invalid authentication is rejected before writes.

The planning uniqueness key is `(repository, provider, external_id, content_digest)`. The content
digest covers title/body; label changes and update timestamps do not create another version.
Provider/delivery IDs also deduplicate deliveries; reuse with different payload bytes is rejected.
Out-of-order older ticket observations cannot overwrite newer ones. Distinct providers have
separate identities. A deterministic Temporal workflow ID is derived from the planning key.

The durable dispatcher claims leased intents, freezes the first model/input snapshot and
reserves the existing repository execution slot. Busy repositories queue rather than run
concurrently. A start timeout is reconciled using the same Temporal ID before any new start;
Temporal rejects duplicate workflow IDs. Worker restart recovers expired leases. Configuration
updates use optimistic revision checks. Pending automatic intents from older configuration
revisions stop. Blocked/completed versions remain deduplicated; this milestone does not offer
a same-version paid rerun button. Change the requirement deliberately for a new version.

Intake is durable across API/worker restarts. This does not solve all recovery needs of the
older standalone-run path or replace PostgreSQL/Temporal backup and restore procedures.

## Provider contracts and ingress

`TicketProvider.normalize` produces `ExternalTicket` with provider, external_id, key, title,
body, acceptance_criteria, labels, url, content_digest, updated_at, repository and open state.
Routing is operator configuration, never a repository name supplied in ticket prose.

| Endpoint | Verification | Scope/normalization |
| --- | --- | --- |
| `POST /api/webhooks/github` | Raw-body HMAC-SHA256 in `X-Hub-Signature-256` (`sha256=…`) | Issues only; exact configured repository; PRs excluded |
| `POST /api/webhooks/linear` | Raw-body HMAC-SHA256 in `Linear-Signature`; signed body timestamp within 60 seconds | Issue events in configured team; expanded labels or explicit label-ID mapping |
| `POST /api/webhooks/jira` | Raw-body HMAC-SHA256 in `X-Hub-Signature` (`sha256=…`) | Issue created/updated/deleted in configured project; Markdown or Atlassian Document Format description |

Missing or invalid secrets fail closed with HTTP 403. Payloads are bounded to 256 KiB.
GitHub uses `X-GitHub-Delivery`, Linear uses `Linear-Delivery`, and Jira uses
`X-Atlassian-Webhook-Identifier` when supplied, otherwise a digest of the signed payload.
Unknown event types/scopes are recorded as ignored. These routes use signature authentication
instead of the local dashboard Origin header. No unsigned shared-token fallback is enabled.
Atlassian Connect JWT authentication is not supported by this adapter.

GitHub polling and manual selection read the authoritative issue. Linear/Jira are signed-event
adapters in this milestone, not OAuth/API synchronization connectors: they use the newest received
signed snapshot. Missed external changes cannot be detected until another webhook is received.
Their webhook paths are fixture-tested, not live-account tested. GitHub polling is the supported
local-first path without external connectivity into the machine.

Provider source references:
- [GitHub webhook validation](https://docs.github.com/en/webhooks/using-webhooks/validating-webhook-deliveries)
- [Linear webhook signatures and timestamps](https://linear.app/developers/webhooks)
- [Jira webhook secret signing](https://developer.atlassian.com/cloud/jira/platform/webhooks/)

## Operator configuration

The Compose gateway remains bound to `127.0.0.1:4180`. Polling uses outbound GitHub access,
requires Issues read access, and needs no external tunnel. Poll interval is configurable from
30–3,600 seconds. A maximum of 1,000 issue records per scan prevents unbounded pagination;
exceeding this limit stops the scan visibly rather than silently dropping later pages.

For optional webhooks create `.secrets/webhooks.env` locally, keep it untracked and mode 0600:

```dotenv
TICKET_GITHUB_WEBHOOK_SECRET=<independent-random-signing-secret>
TICKET_LINEAR_WEBHOOK_SECRET=<Linear-webhook-signing-secret>
TICKET_LINEAR_TEAM_ID=<allowed-team-id>
TICKET_LINEAR_LABEL_MAP={"<ready-label-id>":"ready-for-ai"}
TICKET_JIRA_WEBHOOK_SECRET=<Jira-webhook-secret-token>
TICKET_JIRA_PROJECT_KEY=<allowed-project-key>
TICKET_JIRA_BASE_URL=https://your-site.atlassian.net
```

Leave unused providers unconfigured. Copy actual signing secrets only through local secure
configuration. The API loads this file, not the model/provider credential file. Compose sets
`TICKET_REPOSITORY` to the configured repository; update deployment routing together with the
execution profile when onboarding another repository. Recreate the API after editing its secret
environment. Configure the corresponding provider webhook to use the same secret and issue
subscriptions. Jira must use a secret-token-signed webhook, not an unsigned Automation request.

External SaaS providers cannot deliver to loopback. Public deployment requires managed HTTPS
ingress, allowed host configuration, rate limiting and production identity/access controls;
none are silently exposed by this local milestone. Do not publish the owner-only dashboard
by forwarding its port. Do not grant Issues write merely for this read-only intake feature.

## API map

- `GET/POST /v1/tickets/config`: read/save mode, label, poll interval and revision.
- `GET /v1/tickets/github/issues`: read-only issue picker via the credential-bearing worker.
- `POST /v1/tickets/github/start`: selected issue number plus expected content digest.
- `GET /v1/tickets/intakes`: recent queue/run outcomes.
- Provider webhook endpoints above: authenticate, normalize and enqueue; no model call in HTTP ingress.

## Verification

See [Milestone 1 intake validation](ticket-intake-validation.md) for exact tests, deployment
results and changed files. No live paid model calls are needed to validate these controls.

In Ticket intake, **External ticket connections** shows the deployment webhook destination,
configured team/project and whether signing credentials are present. Select the destination
repository to inspect the applicable trigger policy. Settings describe local configuration;
confirm provider connectivity by sending a signed event. **Refresh intake status** shows the
latest 30 signed receipts for the selected repository, with their original processing reasons.
Retries of the same delivery retain one receipt. Older receipts without routing metadata and
rejected signatures are excluded. Jira and Linear runs show the source issue key on the
Delivery Board and a source link in the history drawer and run detail when an HTTPS URL is supplied.

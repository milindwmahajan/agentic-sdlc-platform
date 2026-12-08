# Per-agent model configuration

Implemented and locally validated on 2026-12-02. This is an owner-operated pilot,
not a multi-user administration or enterprise authorization system.

## Using the dashboard

1. Open the dashboard and select **Model configuration**.
2. Choose a provider and model for analysis/planning, development/repair,
   independent tests, code review, and security review.
3. Select **Save default profile**. The profile is stored in PostgreSQL.
4. Open **Live pilot run**. Its **Models for this run** section starts with the saved
   defaults and permits overrides for that run. Review these choices before starting:
   initial planning itself uses the selected provider and incurs model usage.
5. Review the plan and its model configuration before approving implementation.

Saving defaults does not change existing runs or open run drafts. Each new run freezes
its selection, which is included in the plan approval digest. Changing models for an
existing run requires starting a new run. There is no automatic provider fallback.
Concurrent profile edits are rejected rather than silently overwriting another save;
reload the profile to resolve the conflict.

## Operator catalog and credentials

`deploy/model-catalog.json` defines approved choices. The current catalog includes
OpenAI `gpt-5.4-2026-03-05` with low or medium reasoning, and `gpt-4.1`.
Environment-configured role defaults are also included automatically. Each entry has
`provider`, `model`, and optionally `reasoning_effort` (OpenAI only: low/medium/high).
Models must support the existing provider adapter's request and structured-output
requirements; listing a model does not make an incompatible API compatible.

The Anthropic adapter is implemented, but no Anthropic choice is enabled in this
installation. To enable one, add an approved model ID to the catalog and configure
`LIVE_ANTHROPIC_API_KEY` in local secret storage. OpenAI uses `LIVE_OPENAI_API_KEY`,
with `LIVE_MODEL_API_KEY` retained for compatibility with the initial setup.
Never enter keys into dashboard fields, tickets, Git, or model prompts. The dashboard
only receives choice identifiers and credential-availability flags.

Rebuild and recreate the live worker after changing the catalog or its environment:

```sh
docker compose -f compose.yaml -f compose.live.yaml up -d --build --no-deps live-worker
```

Choices without a configured provider credential are disabled. Before reading the
repository or generating a plan, the worker checks selected model access using the
provider's read-only model metadata endpoint. This proves account access, not inference
compatibility or output quality. Inference errors still stop the run; they do not trigger
an unapproved model switch. Anthropic has mocked adapter coverage but no live paid
integration validation in this installation.

Run selections survive default changes while those choices remain approved. Removing
a choice from both the catalog and environment defaults revokes it and blocks further
use. Execution-policy changes also block affected runs. Legacy runs created before
selection version 1 retain their earlier environment-bound configuration behavior.
Provider aliases may change upstream; use snapshot model IDs where available. Actual
returned model identity and usage are retained in execution evidence.

## Implementation and validation

- PostgreSQL migration 4 adds a single default profile with optimistic revision checks.
- `GET /v1/model-profile` returns the profile and worker catalog;
  `POST /v1/model-profile` validates choices and saves with `expected_revision`.
- Live intake accepts role-to-choice IDs, not arbitrary credentials, endpoints, or limits.
- All five roles route through the frozen configuration, including discussion and repair.
- Local write-origin checks remain enforced. Organizational RBAC and administrator
  identities are not implemented; keep the service local.

Validation after review: 159 backend tests, 13 browser tests, lint/type/build checks, and the real
Temporal fixture workflow suite passed. In the deployed dashboard, a temporary security
model change persisted after reload; operator defaults were then restored and saved.
Read-only account checks passed for both configured OpenAI model IDs. No paid generation
run was started for this change, so a real end-to-end run with alternate selections is
not yet additional evidence.

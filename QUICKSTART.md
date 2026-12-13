# Local quickstart

Allow about five minutes **after** Docker, dependencies, credentials and the trusted sandbox image are
prepared. A clean machine may need longer for installation and image downloads. No paid calls are needed
to start the dashboard or run tests. AI drafting, planning and development require an explicitly authorized
run and a funded provider account.

## 1. Prerequisites

- Docker Desktop running with Compose v2 and Buildx supporting `--max-used-space`; at least 5 GiB free disk recommended.
- Python 3.12 or 3.13, `uv`, Node/npm and Git.
- A compatible GitHub repository: Python (`pyproject.toml` and pytest tests) or native Node
  (`package.json`, `node:test` tests, and `tsconfig.json` for TypeScript).
- A vetted, immutable dependency image. Onboarding does **not** install arbitrary repository dependencies.
  The starter image procedure below targets the included pilot manifest; other dependencies require an
  operator-reviewed image and repository preflight.

```sh
uv sync --frozen
cd apps/dashboard
npm ci
cd ../..
mkdir -p .secrets
chmod 700 .secrets
cp deploy/live.env.example .secrets/live.env
chmod 600 .secrets/live.env
```

Edit `.secrets/live.env` locally. Never paste keys into chat, tickets or source files:

- `LIVE_GITHUB_TOKEN`: repository-scoped Contents and Pull requests read/write; Issues read.
  Issues write is optional for publishing backlog items. Direct SDLC handoff works without it.
- `LIVE_OPENAI_API_KEY`, `LIVE_ANTHROPIC_API_KEY`, `LIVE_GEMINI_API_KEY`, or `LIVE_OPENAI_COMPATIBLE_API_KEY`: configure keys for the providers you want to use. You can also add or rotate provider keys anytime without restarting containers via `uv run python scripts/configure_models.py`.
  `LIVE_MODEL_API_KEY` remains supported for existing OpenAI setups.
- `LIVE_MODEL_PROVIDER` and `LIVE_MODEL`: select an available model; use the dashboard for per-role choices.
- `LIVE_SANDBOX_IMAGE`: immutable `sha256:...` ID of the trusted runtime image.
- Leave `SDLC_PAID_EMBEDDINGS` unset (default). Local retrieval spends no model tokens.

For the included pilot starter, `uv run python scripts/build_sandbox.py /absolute/path/to/task-tracker-pilot`
checks the locally inspected manifest hashes and prints the image ID. If those hashes differ, stop and
review the dependency runtime instead of bypassing the check. Existing installations retain their
configured runtime; `scripts/update_python_runtime.py` upgrades only its trusted harness.
After rebuilding and restarting the local stack, send a repository preflight with its current revision,
`baseline: true` and `use_configured_runtime: true` to `POST /v1/repositories/preflight`.
Run this with no active work in that repository. The preflight adopts the configured runtime only
after its offline baseline passes, while retaining the repository's existing execution limits.


### Optional Node/TypeScript runtime

After installing the dashboard dependencies, build the trusted Node runtime:

```sh
uv run python scripts/build_node_sandbox.py
```

Copy the printed immutable `sha256:...` image ID into `LIVE_NODE_SANDBOX_IMAGE` in `.secrets/live.env`.
The build uses the same `node:22.14.0-alpine` base as the dashboard and the locally installed TypeScript
compiler. It runs no npm/apk installs or repository scripts. Missing cached base layers may still need
to be restored; the build is not promised to use zero disk. Keep at least 2 GiB free (5 GiB preferred).
Optional locally present Node type declarations are copied; repository-specific packages must already
exist in a separately vetted image under `/opt/deps/node_modules`. No dependency installation occurs
in verification containers. Retain image IDs referenced by approved repository profiles.

In **Repositories**, select **Node/TypeScript · node:test**. Choose **Syntax checks** or **tsc --noEmit**.
Native TypeScript execution strips erasable types; it does not type-check automatically. The compiler
preset checks the frozen repository tsconfig scope and requires its imported type declarations.
Test discovery includes `.test.ts`, `.spec.ts`, `.test.js` and `.spec.js`, including beside source files,
and supported JS/TS files under `tests/`. Tests must register real `node:test` cases; empty/skipped suites fail.

This adapter does not run Vitest/Jest, npm scripts, JSX/TSX or bundler transforms. Such repositories need
a separate reviewed execution preset/runtime; the doctor must fail rather than silently skip their tests.
Full Next.js/React/Vitest applications are **not certified by this native Node preset**.
Its pure Node modules can be isolated into a compatible service/test harness; full application onboarding
requires a future framework adapter. TSX files can be indexed for context even though this runner does
not execute them. Repository tree/context size limits still apply.

## 2. Start and check

```sh
# Optional after onboarding a repository and passing Repo Doctor: set the default
# dashboard selection and Jira/Linear webhook destination in a gitignored root .env file:
# echo "TICKET_REPOSITORY=owner/repo" >> .env
uv run python scripts/deploy.py
uv run python scripts/doctor.py
```

Open **http://127.0.0.1:4180**. The migration seeds the existing pilot configuration without deleting
runs or backlog history. `doctor.py` checks host disk, secret permissions, Docker/Compose, all six services,
API, schema, pgvector, Temporal and worker/watcher readiness. Simulation-only startup is also available
with `docker compose up --build -d --wait`; the live-worker checks will correctly report unavailable.

### Configure models and providers

1. Store or update provider keys in `.secrets/providers/providers.env` (`chmod 600`) without restarting running containers:

```sh
uv run python scripts/configure_models.py --provider anthropic
uv run python scripts/configure_models.py --provider gemini
uv run python scripts/configure_models.py --provider openai_compatible --slot openrouter --base-url https://openrouter.ai/api/v1 --check
uv run python scripts/configure_models.py --list
```

2. Open **Model configuration** in the dashboard to:
   - Inspect configured key readiness per provider and click **Discover models (free)** to list accessible models (`0` tokens).
   - Register custom model IDs for OpenAI, Anthropic (Claude), Google Gemini, or OpenAI-compatible endpoints.
   - Add custom OpenAI-compatible endpoints (remote endpoints require `https://`; local loopback URLs such as `http://host.docker.internal:11434/v1` or `http://127.0.0.1:11434/v1` are allowed for local runtimes like Ollama, with optional API key slots).
   - Pick any approved provider/model independently for each agent role (`planner`, `implementer`, `test_author`, `code_review`, `security_review`) globally or per run.

## 3. Onboard a repository

Open **Repositories → Onboard repository**, enter `owner/repo`, default branch, display name and allowed
paths. Commands are fixed pytest/Ruff presets, not shell scripts. Save and run **Preflight Check** with
baseline verification. Select the repository once it is ready. Editing its policy invalidates readiness.

Repo Doctor checks reachability, layout, capability probes and isolated tests. Write permissions cannot
be proven by read-only probes and appear **unverified** until actually exercised. Missing optional
Checks/Administration access does not block a manual-merge workflow. A failing baseline or unsupported
dependency image must be resolved before paid work.

## 4. Create an approved requirement

Open **Backlog**. Author a title, requirement and explicit testable acceptance criteria; include constraints,
out-of-scope items and dependencies when applicable. Manual authoring costs nothing. Optionally request
AI drafts and answer clarification questions (maximum three rounds). Approve the exact ticket revision.
Editing an approved ticket requires approval again.

Choose **Publish to GitHub Issues** or **Start SDLC Run**. Publishing requires Issues write permission;
a 403 leaves the approved ticket intact. Applying `ready-for-ai` is a separate choice. Ticket approval
is not plan approval.

Alternatively use **Ticket intake → Browse Open Issues**, inspect readiness and select a ticket. The
copyable Markdown template explains the required sections. Manual-only intake is the default.
Opting into label-triggered polling permits planning only for ready, explicitly labelled tickets.
Local polling needs no tunnel. Webhook adapters require configured signature secrets and reachability;
GitHub Issues is the live provider, while Jira/Linear normalization is fixture-tested.

## 5. Discuss, approve, verify, merge

Planning stops at **Awaiting Plan Approval**. Discuss questions or request changes, then approve the latest
plan version. Implementation, independent tests and isolated verification run before independent code
and security reviews. Evidence belongs to a specific candidate SHA. A failed gate stops publication.

Review the verified PR in GitHub and merge manually. Refresh its status or wait for background reconciliation.
If main advances or conflicts, choose **Update Against Latest main & Reverify**, confirm paid work and approve
the new plan. Recovery runs full checks/reviews again and uses a Git lease to avoid overwriting external commits.

## 6. Operate and stop

Use **System health** for service readiness, disk warnings and active policies. Run `scripts/doctor.py`
on the host for physical disk space. A warning is not permission to delete database volumes.

```sh
docker compose -f compose.yaml -f compose.live.yaml down
```

Do not add `--volumes` unless intentionally deleting persisted data. See
[operations](docs/operations-and-context.md) for cleanup, backup and recovery guidance.

## Optional protected operator mode

Local mode requires no sign-in. For a protected operator deployment, create `.secrets/operator.env`
with owner-only permissions (`chmod 600`) and configure it locally:

```dotenv
SDLC_AUTH_MODE=token
SDLC_OPERATOR_TOKEN=<generate-a-long-random-secret-locally>
SDLC_OPERATOR_LABEL=Release Operator
SDLC_COOKIE_SECURE=true
SDLC_ALLOWED_ORIGINS=https://your-approved-console.example
```

The optional file is loaded only by the API. Never commit or paste the real token. Use TLS and an
appropriately configured ingress before remote exposure; the supplied gateway remains loopback-only
and permits only localhost hostnames. For testing token mode **only on local HTTP loopback**, explicitly
set `SDLC_COOKIE_SECURE=false`. Do not use that setting for a shared remote deployment. Redeploy with:

```sh
uv run python scripts/deploy.py
```

Sign in using the configured operator token. No token is saved in browser storage. Use **Sign out** to
revoke the session. Sessions expire after eight hours; rotating the configured token and recreating the
API invalidates existing sessions. One shared token identifies a shared operator; separate user accounts
and RBAC are not implemented. Omit `operator.env` (or set its mode to `local`) for the default local flow.

Run Detail provides **Export audit bundle** (JSON) and **Markdown report**. Verify a downloaded JSON file:

```sh
uv run python scripts/verify_audit_bundle.py /absolute/path/to/sdlc-audit.json
```

Keep its digest in a separately trusted system if later tampering must be detectable. Verification
confirms file integrity, not that model reviews are infallible or that missing evidence passed. Exports
include the last recorded PR observation; refresh PR status before exporting if a human recently merged.

## Follow delivery on the board

Choose **Delivery Board** in the sidebar. Use **Live delivery & backlog** for the active repository,
or **Simulations · no paid calls** for a video demonstration. Cards move as recorded run states change.
Click a card for the transition history and use **Open run, approvals & evidence** for human decisions.
**Create simulation for demo** opens the existing simulation form; approvals remain explicit.
Simulation completion is labelled **Demo Complete**, while **Done · Merged** requires a real merge.
See [the board workflow](docs/product-workflow.md#delivery-board-current) for timing and boundaries.

## Analytics and in-board approvals

Open **Analytics** for live delivery evidence. Choose repository scope and date window; use the
separate Simulation mode for demo metrics. Missing usage or timing data is not counted as zero.
The board drawer now lets you approve plans and acknowledge simulated reviews inline. Approved
backlog tickets can start planning after an explicit paid-planning acknowledgement. Old stopped
attempts are hidden by default with a visible count; uncheck the historical filter to inspect them.

## Plan an epic before starting implementation

1. Select the repository, then open **Epics & Queue → New epic**.
2. Enter the business outcome, success criteria, exclusions and constraints; choose **Create epic**.
3. Add proposed tickets and pre-mortem risks manually, or open **AI epic planner**, acknowledge the
   paid call and generate a proposal. Refresh/select the latest epic after the job finishes.
4. Answer clarification questions and refine, or edit manually. Review acceptance criteria, duplicate
   notes and hard dependency reasons. Sequence expresses preference; dependencies block execution.
5. Save, **Submit breakdown for approval**, confirm the review, then **Approve epic breakdown**.
6. Choose **Create approved backlog tickets**. This is idempotent and starts no paid implementation.
7. In the execution queue, adjust priority/sequence and open an eligible ticket. Start its SDLC run
   explicitly and review the implementation plan separately. Final merge remains manual.

Existing standalone backlog items remain usable. Their free-text Dependencies field is not automatically
converted into enforced links; use **Structured dependencies** in the ticket editor to review and save
those links. This changes the requirement revision and requires fresh ticket approval.

### Review a project and close an epic

Open **Product Owner** in the sidebar, select **New project**, and group your existing
epics around a business outcome. Expand an epic in **Project hierarchy** to inspect
stories and dependencies; **Decisions** takes you to the existing approval screens.
Choose **Review epic outcome** when you are ready to accept delivery. Confirm the
success criteria, document any unfinished-story deferrals, and submit an acceptance
summary. Ongoing or unconfirmed work must be resolved first. Closed/cancelled epics
must be reopened before their stories can start or change. This view spends no model
tokens and does not merge or deploy code.

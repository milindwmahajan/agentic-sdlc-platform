# Self-service repository onboarding and Repo Doctor

v1.0 supports multiple GitHub repositories through `python-pytest-ruff` and `node-typescript` adapters. Repository
profiles are stored in PostgreSQL. Onboarding an additional compatible repository needs no JSON edit
or application-container rebuild. Human plan approval and manual GitHub merge remain required.

## User journey

1. Open **Repositories** in the dashboard and choose **Onboard repository**.
2. Select the execution stack, then enter `owner/repository`, display name, target/default branch, allowed paths and any additional
   protected paths. For a flat layout include the relevant module/package paths (for example `app.py`
   or `app/**`); the initial allowlist is for `src/` layouts. Save the draft.
3. Click **Run Preflight Check**. This spends zero model tokens and performs no GitHub write probes.
   It checks repository/branch access, current HEAD, permissions, file/layout constraints, and the
   existing baseline in the offline non-root sandbox. The result and capability matrix persist.
4. When ready, choose the repository in **Active repository**. The selection is per browser tab and
   binds backlog, issue browsing, ticket intake settings and new live runs. Historical simulation runs
   are global demonstrations; live runs are filtered by repository.
5. Author/approve a backlog item or select a ready issue. Existing plan approval, isolated agents,
   verification, PR reconciliation/recovery and manual merge continue on that repository.

Editing a profile increments its revision, removes readiness, and requires another preflight. Disabling
it blocks new paid work. Saving an edited disabled profile creates a draft that can be checked again.
Slugs are immutable; create another profile to change repository identity. Existing history is retained.

## Readiness and capability interpretation

States are `draft`, `preflight_failed`, `ready`, and `disabled`. A metadata-only API preflight is available,
but it cannot mark a new profile ready: the baseline must pass first. The UI requests the full baseline.
A ready result means observed read capabilities, policy validation and baseline execution passed; it is
not a guarantee that every future generated change or GitHub write will succeed.

| Capability | Treatment |
| --- | --- |
| Repository metadata/default branch/Contents read | Required and verified through actual reads |
| Pull Requests read, Issues read | Required for the Ticket-to-PR workflow |
| Contents write, Pull Requests write | Required to publish code/PRs, explicitly **unverified** by read-only probes |
| Issues write | Optional for publishing backlog tickets; direct handoff needs no issue-write scope |
| Checks/Statuses read, Administration read | Optional for manual merge; failure does not block baseline readiness |

GitHub read responses cannot conclusively establish all fine-grained token write scopes. The doctor
never creates an issue, commit, ref or PR to test them. Confirm Contents/Pull Requests write in the
configured token before a real publication. GitHub's 403 during publication remains a stopped operation,
not a silently ignored check. Unavailable optional administration checks may also mean no protection
resource exists; they are not a conclusive claim about the token's permissions.

The existing server-side GitHub credential must already cover each selected repository. This milestone
does not grant access, display tokens, or install a GitHub App. New credential grants remain an operator
setup step. Linear/Jira retain their operator-configured mapping; signed GitHub issue events route only
to onboarded repository identities.

## Supported Python/runtime boundary

Repositories need `pyproject.toml`, a discoverable `tests/` suite, compatible existing dependencies and
UTF-8 regular source files within the existing bounded context limits (150 tree entries, 240 KB selected
content, bounded file sizes). `src/` and flat layouts are supported with an appropriate allowlist. The
trusted runtime supplies Python, pytest, Ruff and the currently installed dependency set. It does **not**
run repository Dockerfiles, execute install hooks, fetch packages, contact external test services, or
silently rebuild dependencies during onboarding. Missing packages, required network services, skipped
suites, lint failures or unsupported layouts fail preflight with baseline output.

An operator can provision an additional vetted dependency runtime outside this milestone. This is not
a claim of support for arbitrary Python environments, Java/.NET or hostile multi-tenant execution.
The platform remains a local single-owner application; repository scoping is not tenant RBAC.

## Execution safety and versioning

- Commands are structured arrays validated against fixed presets: `['pytest','tests']` and
  `['ruff','check','.']` (the legacy `src/tests` Ruff target is also supported). No shell strings,
  arbitrary executables, injected flags or custom scripts are accepted. The trusted harness expands
  these to fixed pytest reporting/format-check operations using argv, never `shell=True`.
- The controller transfers a separate trusted policy file into the stopped sandbox. Candidate source
  cannot choose commands, images, host mounts, environment or network permissions.
- Verification runs offline as UID/GID 10001, with a read-only root filesystem, no capabilities,
  no provider credentials, bounded CPU/memory/process/output/time limits and no host mounts.
- CI, Dockerfiles, compose files, secrets/key paths, lockfiles, manifests and Python startup/test hooks
  remain blocked even when omitted from the editable protected list. Existing tests are immutable during
  candidate generation. Custom protected paths only add restrictions.
- Each paid request freezes its repository profile/revision into workflow history. Activities verify
  readiness/current revision at boundaries; edits or disablement stop subsequent work. They cannot
  interrupt a provider operation already in flight. Plan digests bind repository policy as well as SHA,
  models, image, requirement and plan. Generic repositories never receive the pilot-specific test oracle.
- One active run is reserved per repository, including dispatch windows. Different repositories can
  progress independently within worker capacity. A failing poll for one repo does not starve others.
- Doctor results use revision compare-and-swap; a result from an edited profile is discarded. Repeated
  identical doctor requests share a Temporal operation ID. If a doctor is interrupted, reload its stored
  report; save a new profile revision before retrying an irrecoverably failed operation.
- Provider/model prompt policy is versioned. Recovery creates a fresh plan under current execution policy
  while retaining the old run's model-role choices; old historical evidence is not rewritten.

## Persistence and backward compatibility

Migration 9 seeds the existing `example/task-tracker-pilot` profile once from its previously
validated configuration. Later migrations never overwrite registry edits. Existing run snapshots,
backlog items, approvals, PR records and the pilot intake configuration are retained. The legacy pilot
reservation is bridged to the repository reservation table. Historical file-based profiles remain a
compatibility fallback for old workflow histories and deterministic test fixtures; production API and
worker defaults enable registry enforcement.

New tables: `repositories`, `repository_run_slots`, `repository_intake_config`. Ticket intake intents
also freeze `repository_profile`. The pilot keeps its existing intake config; other repos get separate
CAS-versioned configs. Backlog items already carried repository identity and are now scoped on reads,
mutations, clarification sessions, jobs and handoff. Signed webhook delivery and ticket-version
idempotency continue to apply.

API: `GET/POST/PUT /v1/repositories`, `POST /v1/repositories/preflight`, and
`POST /v1/repositories/disable`. Mutations retain the local-origin/client-header gate. The selected
repository is carried in `X-SDLC-Repository`; omitting it selects the seeded pilot in production.

The platform upgrade includes `scripts/update_python_runtime.py` to update the trusted harness in a
new immutable local image, without running a repository build. It updates only the local sandbox image
setting. This is a platform maintenance step, not something users perform for every repository.

For native Node presets, runtime setup and framework limits, see [Quickstart](../QUICKSTART.md#optional-nodetypescript-runtime). Changing stacks resets the command presets and requires a new preflight.

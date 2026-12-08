# Milestone 8 — v1.0 validation record

Validated locally on December 3, 2026. This release adds bounded Node/TypeScript execution alongside Python. No paid model calls were used for validation. Human plan approval and manual GitHub merge remain mandatory.

## Verification evidence

| Verification | Result |
| --- | --- |
| Ruff lint and formatting | Passed; 141 Python files formatted |
| Backend pytest | 413 passed, zero skips; one upstream Starlette/httpx deprecation warning |
| Playwright desktop/mobile | 84 passed, zero skips |
| Deployed browser checks | 4 passed |
| Temporal/PostgreSQL integration | 31 PASS groups across 8 scripts |
| Real Python sandbox | 3 PASS groups |
| Real Node/TypeScript sandbox | 4 PASS groups |
| Deployed simulation smoke | 6 PASS groups |
| Dashboard production build | Passed |
| npm audit | Zero vulnerabilities |
| Local doctor | 15/15 checks passed; host disk warning remains |

Counts refer to test cases or script PASS groups as indicated, not interchangeable test totals. Local diagnostic logs are in ignored `.artifacts/diagnostics/m8-*`.

The new polyglot integration script exercises real PostgreSQL persistence, Temporal orchestration and Docker verification, with deterministic model and GitHub adapters. It covers repository preflight, backlog approval, intake, human plan approval, isolated tests and independent reviews, PR reconciliation, and integrity-checked JSON/Markdown audit export. Python runs in local authentication mode; Node runs in token mode, includes a repair, and verifies session logout revokes evidence access. GitHub publication/merge outcomes in these tests are mocked; this is not evidence of a new live GitHub merge.

Real sandbox checks cover non-root execution, disabled networking, no inherited secrets/socket, read-only root, failures/empty or skipped tests, and cleanup. Node checks include co-located TypeScript tests, syntax failure and compiler failure. No verification containers or staged images remained after validation.

## Deployment and storage

The local deployment at http://127.0.0.1:4180 runs version 1.0.0 in default local authentication mode. All six Compose services are healthy: API, dashboard, PostgreSQL, Temporal, worker and live worker. Both execution runtimes report `ok`; database schema is 12 and pgvector is 0.8.7.

Final doctor measurement: **2.62 GiB host free space** (2,815,074,304 bytes). This exceeds the 2 GiB blocking threshold but remains below the preferred 5 GiB green threshold. Disk checks remain enforced; continued builds may require additional capacity. Docker VM free space is a separate measurement and does not replace the host gate.

Cleanup removed unused build cache, disposable Swift/font caches and an unused official PostgreSQL image after checking that no container referenced it. Existing named volumes, application data, repositories, secrets, browser profiles and running containers were preserved. The disposable integration database was removed after testing. Deployment now prunes platform-labelled dangling images and adapts unused build-cache cleanup to host pressure; it checks disk headroom again after deployment.

The Node runtime uses the exact dashboard base, `node:22.14.0-alpine`. Only part of that base was cached, so Docker restored approximately 51 MB of compressed base layers. This was not literally zero additional disk: the resulting runtime has about 235.5 MB unique Docker image usage. No new base-image family or runtime npm/apk dependency installation was introduced. The trusted TypeScript compiler comes from the dashboard's existing dependencies. Runtime image IDs are pinned and a version-specific local tag preserves the built runtime across future builds.

## Supported capabilities and limits

- Python: the existing `python-pytest-ruff` execution adapter.
- Node: `node-typescript`, native `node:test`, fixed `node --test`, syntax-only `node --check`, or explicitly selected `tsc --noEmit` compiler verification. Commands are structured presets, never arbitrary shell strings or npm scripts.
- Native TypeScript stripping is not type checking. Compiler checks respect the frozen repository tsconfig; appropriate type dependencies must already exist in a vetted runtime when needed.
- Node manifests, lockfiles, config files and existing tests are protected. Candidate changes pass fresh verification and independent reviews; immutable test/manifest rules remain in effect.
- Repository-scoped, commit-bound context supports lexical JS/TS/TSX module/export summaries and exact source lookup. These are not a semantic TypeScript compiler index.
- Existing bounded repository limits (150 tree entries / 240 KB checked source) remain. Arbitrary monorepos are not supported.
- JSX/TSX execution, Vitest/Jest, Next.js builds, bundler aliases and transforms requiring a framework toolchain are outside this adapter. Full Next.js/Vitest/TSX applications are **not certified by this milestone** and need a separately reviewed framework adapter/runtime.
- Local Compose is not a high-availability, multi-tenant deployment. Shared operator-token authentication is not individual enterprise IAM/RBAC. Docker isolation and npm audit results are not an independent penetration test or a comprehensive OS-image vulnerability assessment.

## Sign-off

**GO for the documented, bounded Python and native Node/TypeScript local/operator workflows.** No claim is made that arbitrary repositories or every production environment are certified. The remaining host disk warning and framework limitations above are explicit operating boundaries. No remote push was performed.

## Files added or changed

- `ARCHITECTURE.md`
- `QUICKSTART.md`
- `README.md`
- `apps/dashboard/package-lock.json`
- `apps/dashboard/package.json`
- `apps/dashboard/src/Repositories.tsx`
- `apps/dashboard/tests/repositories.spec.ts`
- `deploy/live.env.example`
- `deploy/node-sandbox/Dockerfile`
- `deploy/node-sandbox/harness.cjs`
- `deploy/node-sandbox/reporter.cjs`
- `docs/milestone-8-validation.md`
- `docs/repository-onboarding.md`
- `pyproject.toml`
- `scripts/build_node_sandbox.py`
- `scripts/check_node_sandbox.py`
- `scripts/check_polyglot_workflows.py`
- `scripts/deploy.py`
- `scripts/doctor.py`
- `services/platform/src/sdlc_platform/backlog/worker.py`
- `services/platform/src/sdlc_platform/live/activities.py`
- `services/platform/src/sdlc_platform/live/baseline.py`
- `services/platform/src/sdlc_platform/live/policy.py`
- `services/platform/src/sdlc_platform/live/providers.py`
- `services/platform/src/sdlc_platform/live/sandbox.py`
- `services/platform/src/sdlc_platform/live/task_contracts.py`
- `services/platform/src/sdlc_platform/live/worker.py`
- `services/platform/src/sdlc_platform/live/workflow.py`
- `services/platform/src/sdlc_platform/operations.py`
- `services/platform/src/sdlc_platform/repositories/doctor.py`
- `services/platform/src/sdlc_platform/repositories/models.py`
- `services/platform/src/sdlc_platform/repositories/store.py`
- `services/platform/src/sdlc_platform/retrieval.py`
- `services/platform/src/sdlc_platform/stacks.py`
- `tests/test_node_stack.py`
- `tests/test_operator_audit.py`
- `uv.lock`

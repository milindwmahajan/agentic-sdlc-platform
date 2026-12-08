# Pilot Repository Assessment

Date: 2026-12-02
Method: Read-only inspection of local Git metadata, manifests, selected source/tests, and CI definitions.
Limit: No fetch, GitHub permission/rules check, baseline test execution, dependency installation, live provider call, or repository modification was performed. Local remote configuration does not establish current remote freshness or write access.

## 1. Recommendation

Select **a Next.js/TypeScript web app (`example-web-app`) as the primary framework candidate** and **a standard-library Python repo (`example-python-lib`) as the Python portability candidate**, subject to onboarding gates below. Neither is currently certified eligible. Use a disposable GitHub sandbox repository or an explicitly designated non-production target for the first end-to-end merge demonstration. Do not merge demo/seeded changes into a production-connected branch.

Do not publish, fork, create a remote repository, modify protections, or push existing local work as part of this assessment. Remote setup and the specific pilot ticket/target branch are next-step decisions.

## 2. Candidate inventory

| Candidate | Local evidence | Assessment |
|---|---|---|
| example-web-app | Clean tree; GitHub origin; Next.js/TypeScript; Vitest tests; CI configuration | Primary candidate: full web app with relevant existing checks |
| example-secondary-web | Clean tree; GitHub origin; Next.js; unit/integration test files | Backup TypeScript candidate; overlaps primary stack |
| example-node-service | GitHub origin; Node test runner; active local edits | Defer to avoid disturbing active work; clean isolated revision would be necessary |
| example-python-scripts | Unit test files; no origin | Less suitable than clean Python candidate |
| example-python-api | Python project and CI file; not a Git repository | Needs repository packaging and remote setup; larger dependency surface |
| example-python-lib | Clean Git tree; standard-library Python; tests and offline CI; no origin | Preferred secondary candidate, pending GitHub setup |
| example-third-party-repo | Upstream third-party repo; local modifications | Exclude as primary pilot: upstream third-party repo and unrelated active work |

## 3. Primary: `example-web-app`

- Local source: `<local-checkout>/example-web-app`
- Configured origin: `https://github.com/example/web-app.git`
- Inspected HEAD: `68cff784862f20b6b4d584d074f2b1592869eca7`
- Working tree: clean at inspection.
- Source exists here; this is different from the earlier chat workspace containing review documents.
- `package.json`: Next.js scripts; Node engine `>=18.17.0`; CI selects Node 20. Validate a supported, reproducible runtime during onboarding rather than silently upgrading it.
- CI: `.github/workflows/ci.yml`, named `Application checks`.
- Triggers: pushes to `main`, `develop`, and `codex/**`; PRs to `main`.
- Tests: Vitest config includes `src/**/*.{test,spec}.{ts,tsx}`.

### Existing verification contract

CI currently describes:

1. `npm ci`
2. `npm run typecheck`
3. `npm run lint`
4. `npm test -- --run`
5. `npm run test:knowledge:coverage`
6. An isolated PGlite migration check with a pinned package installed under the runner's temporary directory.
7. `node scripts/test-google-sync.mjs`
8. `npm run build`

CI uses placeholder build values for provider configuration. Do not copy `.env*` from this local checkout. Reproduce the CI environment using an approved profile and inspect test setup for accidental network access before baseline execution.

The regular Vitest coverage configuration contains thresholds, but the normal CI test command does not by itself prove that general coverage is measured. The separate knowledge-publication coverage command is explicitly invoked. Preserve this distinction in the onboarding profile; do not claim all tests enforce the configured general coverage threshold.

### Proposed first ticket — not an observed production defect

Candidate enhancement: validate retry configuration before executing the callback in `src/lib/utils/retry.ts`.

Draft criteria for owner review:

- Reject invalid retry-count values before invoking the callback; define supported range explicitly.
- Validate delay/multiplier values with an agreed finite/non-negative or positive contract.
- Preserve behavior for valid options and current defaults.
- Add boundary tests and ensure existing retry tests still pass.
- No changes to billing, authentication, provider behavior, database schemas, or deployment configuration.

Why this scope: the utility and `src/__tests__/utils/retry.test.ts` already exist, and the behavior can be tested without live calls. However, it is a shared utility, so impact analysis must inspect consumers. This is a proposal requiring requirement/plan approval, not authorization to edit it.

### Eligibility blockers

- Verify GitHub access, current remote base, branch protections, required check identities, merge strategy, and pipeline triggers.
- Select a non-production merge destination for demonstration. Current hosting/pipeline behavior is not remotely verified.
- Execute all required baseline checks in an isolated, credential-free environment and record results.
- Validate protected paths and execution/network profile.
- Approve a bounded ticket and acceptance criteria.
- Existing workflow does not list `merge_group`; if a merge queue is required, maintainers must explicitly address that integration before enrollment.

## 4. Secondary: LLM Engineering Essentials

- Local source: `<local-checkout>/llm-engineering-essentials`
- Inspected short HEAD: `24409e3`; clean working tree.
- No configured origin; no GitHub repository eligibility is established.
- `pyproject.toml`: Python `>=3.11`, no declared runtime dependencies.
- `.github/workflows/check.yml`: runs `python scripts/check.py` on Python 3.11 and 3.14 for pushes and PRs.
- `scripts/check.py`: unittest discovery, documentation checks, diagnostics, offline examples, and a dry-run model example.
- Existing regression tests cover malformed local progress, CLI validation, and mocked model/provider failures.

This is a teaching/reference project, not a production service. That makes it useful for repeatable demonstrations but means it cannot alone establish enterprise workload readiness.

### Proposed first ticket

After inspecting the exact CLI contract, choose a small user-facing validation or help-message improvement with deterministic offline behavior. Require tests for success, invalid input, unchanged exit-code behavior, and no network access. Do not invent a bug or mark existing behavior broken without reproducing it.

### Eligibility blockers

- Choose whether to publish this project or use a separate sanitized pilot repository; check included material before publication.
- Establish the authorized GitHub remote and non-production target.
- Run the offline baseline in a clean image for both supported CI versions.
- Confirm test script side effects remain within the disposable workspace.
- Approve the specific ticket and repository profile.

## 5. Onboarding order

1. Validate platform state/approval/verification behavior with local fake adapters and fixture repositories.
2. Validate container isolation and provider integration contracts.
3. Establish a disposable GitHub target and approve the selected pilot ticket.
4. Run the actual repository baseline; a discovered failure becomes setup work, not an ignored warning.
5. Demonstrate a full ticket-to-human-authorized-merge cycle.
6. Repeat with the different-language candidate to test portability.

The web application is a framework candidate; a smaller Python sandbox may be the first remote execution if its onboarding completes sooner. Selection is not permission to affect production.

## 6. Evidence scope

No baseline-pass claim is made. No tests, images, or historical screenshots were treated as proof of current health. Source inspection supports only suitability and known setup requirements. Revalidate all metadata at onboarding because local and remote revisions may have changed.

## Update — dedicated sandbox pilot selected (2026-12-02)

The owner chose a new private repository for the first step-by-step pilot: https://github.com/example/task-tracker-pilot . Local checkout: `<local-checkout>/task-tracker-pilot`. Starter PR: https://github.com/example/task-tracker-pilot/pull/1 on `codex/pilot-starter`; reviewed and merged as `ca207b59edcb8475f438ed342fa8a393ba34557a`. This was an assisted bootstrap merge, not product execution.

The starter has a FastAPI health endpoint, locked dependencies, baseline tests, read-only/non-root Docker service on localhost:4182, and GitHub Actions checks. Four tests, lint/format, Docker build and live HTTP smoke passed locally. Task creation remains a draft in `docs/tickets/001-create-task.md`. The full Next.js web app is deferred for the first live demonstration.

This is assisted preparation, not agent-platform execution. Branch rules, isolated executor, provider permissions, model selection, ticket ingestion, and trusted verification still need implementation/onboarding before live platform runs.

The live implementation is now described in [live-pilot.md](live-pilot.md). The starter tree and dependency hashes are pinned in `deploy/pilot-profile.json`. Credentials and real provider validation remain pending.

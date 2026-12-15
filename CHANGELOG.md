# Release history

## Unreleased

- Configure [shared spending limits](docs/shared-spending.md) for Studio, projects and epics. System health shows estimated spend, reservations and funds available.
- The registered GPT-5.4 planner snapshot uses the same reference price during run admission and analytics.
- Developer repairs receive explicit test ownership and actionable feedback when no edit is returned.

- Implementation and repair retain existing Markdown files explicitly named in the plan when repository policy permits editing them.

- Epic planning retains reported token counts and estimated cost ranges for rejected responses across clarification rounds. Validation feedback shows error categories without rejected field names or values.

- Implementation and repair keep in-scope source paths named by the plan. Model usage now shows the full files included, optional files trimmed and request size.
- Repair feedback references each verification report once. The controller stops when more than 40 findings require review and rejects unchanged repairs.
- Runtime plans require a real source diff. Test-only output can use the existing bounded correction when budget permits.
- Confirmed local model blocks release their own reservations. Uncertain provider outcomes still block blind retries. Historical holds remain unchanged.

- Fixed setup with only compatible providers, including authentication-free endpoints, named credentials and ambiguous model IDs. Provider setup remains accessible without an active default.
- Ticket intake reports unavailable models and budget failures as blocked. Review repairs and verification repairs share the operator repair limit.
- Added an optional estimated USD limit per live run, including plan discussions. See [setup and limitations](docs/project-settings.md).

- Repositories can suggest a workspace and technology from GitHub file names. Review the suggested commands and allowed paths before saving. A passing preflight is still required.
- Each repository can inherit global agent models or choose its own five models and a lower execution call limit. Draft edits preserve existing operator limits.
- Added Ollama, vLLM and OpenRouter templates. Keyless endpoints no longer receive credentials. Named endpoints requiring authentication now require their own key slot. If you previously used a shared compatible key, follow the [migration steps](docs/project-settings.md) before running paid work.

- Studio identifies the exact rejected edit and distinguishes missing paths, mixed formats and ambiguous anchors. Completed format errors can use the existing single correction when budget permits. Rejected text and extra field names stay out of the feedback.
- API test prompts and code review hints address compatible error variants when an endpoint gains new filters or pagination.

- Repairs can use exact edits against the supplied candidate. Reconstructed changes still require finding coverage and protect original and independent tests. Offline repair evaluations use the same format.
- Generated acceptance filenames use concise method and route names. FastAPI guidance calls out missing explicit nulls in published examples.

- Large implementations can use exact edits alongside complete new test files. Studio checks the reconstructed files against the same path, size and test protections.
- Oversized reviews can carry reversible baseline edits alongside the full candidate. Incomplete provider responses retain reported usage and cannot apply partial changes.

- Studio checks outgoing model requests and candidate files for credential signatures, rejects added lint suppressions, and rechecks dependency manifests before formatting and committing.
- Analytics suggests lower-cost models for a controlled trial when matched runs have complete pricing and verification evidence. Operator-selected models remain unchanged.
- Added the offline Task Tracker 02 epic with five dependent tickets and a readiness test.

- Newly materialized tickets include a short snapshot of sibling requirements and dependencies for compatibility review. New Python tests that close off query parameters or scan all routes receive advisory review hints. Existing test protections and approval gates still apply.
- Analytics compares two local evaluation reports by suite and case IDs. The viewer distinguishes fixture runs, missing execution evidence and unknown costs.

- Sandbox formatting budgets the returned JSON file map separately from verification logs. The 400,000-byte test output limit and protected-file checks remain in force.

- Model requests measure the full serialized UTF-8 context and drop lower-ranked optional source files before dispatch. Required changes and their original versions stay intact.

- ST-01 adds merge origin and automation history by approved ticket revision. Runs lists the latest 100 snapshots across modes. Use Analytics for broader history and keep incomplete identities separate.
- ST-02 shows the limiting free space, status time and paid-work floor. The worker checks space again before model calls.
- ST-03 adds a read-only release check. ST-04 adds a repeatable offline pilot suite. ST-05 records dated test counts in Actions run summaries.

- ST-06–08 recover ambiguous epic saves in the same tab and link an approved ticket to its run. Python sandbox reports can expose independent test results by criterion. ST-10 is a read-only comparison. A test name alone cannot establish correctness.
- ST-11–13 preserve paid operation history, block retry with an unresolved provider call or publication and retain the existing one-correction limit. Older runs have no retroactive operation ledger.
- ST-14 keeps scoped hints in evaluation only. ST-15 records the [pilot decision](docs/pilot-decision.md).

### Verify a local release

Use a clean checkout with dashboard dependencies installed. Save a successful report before deployment and repeat afterward. Run from the repository root.

    mkdir -p .artifacts
    uv run python scripts/check_pilot_replays.py
    uv run python scripts/verify_release.py > .artifacts/release-$(git rev-parse --short HEAD).json

Inspect the exit code and report. A mismatch, missing component or unknown result leaves deployment unverified. Compare image IDs to the last known good report. Keep those images available. Check the Temporal replay job and run a free simulation before accepting the release. This checks installed application files and health. It cannot establish schema compatibility, provider availability or deployment outside local Compose.

If a component differs, pause new work in its mode, let active work drain and redeploy affected services. For rollback use the saved compatible image IDs and repeat verification against that checkout. Never delete persistent volumes. GitHub checks do not certify a local deployment.

## 2026-12-13 · 012cd39

- Manual GitHub merge linking preserves the original automation outcome. Protected FastAPI fixture failures stop before paid repairs. Terminal trace suppression is local to the worker.

# PR lifecycle and branch recovery

After publication, a completed workflow retains its original audit history. A separate PostgreSQL
observation tracks GitHub status, and the dashboard overlays it without rewriting old test evidence.
The privileged live worker checks up to 50 oldest open PR records per scan, then waits 60 seconds.
Network delays can extend this interval. The Run Detail **Refresh PR Status** action reads GitHub
immediately without model calls. Closed/merged PRs leave the background scan; explicit refresh remains
available if a closed PR is reopened.

| State | Meaning |
| --- | --- |
| `pr_open_clean` | GitHub reports mergeable and current base matches the run baseline; this is not CI approval. |
| `pr_behind_base` | Target branch advanced since the verified baseline, even if GitHub could merge cleanly. |
| `pr_conflicted` | GitHub reports conflicting/dirty or non-mergeable code. |
| `pr_merged` | GitHub confirms merge; merge SHA and timestamp are recorded. Deployment is not inferred. |
| `pr_closed_unmerged` | Closed without merge. |
| `pr_status_pending` | GitHub has not calculated mergeability; no clean status is assumed. |

Provider errors are shown as unavailable, never as a passing check. Observations include last-check time
and flag PR heads that differ from this run's verified candidate. Historical runs retain their historical
baseline and evidence; follow **View recovery run** for replacement evidence after a platform update.

## Human-controlled recovery

1. Refresh an open stale/conflicted PR. Select **Update Against Latest main & Reverify**.
2. Confirm paid planning. The server rechecks the exact displayed main/head pair, run approval and old
   candidate evidence. External commits, changed targets, forks, closed PRs and changed confirmations
   are refused. A durable recovery intent deduplicates repeated clicks for the original run.
3. A new run starts with **no inherited approval or evidence**. It uses the existing repository slot,
   immutable request and stable Temporal ID; ambiguous starts reconcile that same ID after restart.
4. Fetch latest main and apply the existing onboarding constraints, manifest/protected-file validation,
   and baseline tests before model planning. If main moved since confirmation, stop before model calls.
   The planner/implementer receives the approved requirement, previous approved plan, latest source and
   previous verified candidate diff. It must preserve both current main behavior and acceptance criteria.
5. **Approve the fresh plan**. The approval digest binds current baseline, old head, recovery context,
   current plan, image, models and policy. Plan approval is separate from the recovery click.
6. Run the existing isolated implementation/independent test-author pipeline, bounded repairs, syntax,
   lint, unit/acceptance/current-main regression tests, and independent code/security reviews. All final
   evidence binds the new candidate SHA. Failed or inconclusive checks stop publication.
7. Update the **existing** PR branch using explicit Git
   `--force-with-lease=refs/heads/<branch>:<expected-old-head>`. No unchecked force push is used.
   This enforces expected-head comparison during Git's ref update, including a racing human push.
   Credentials are passed via a temporary askpass helper/environment, never command-line URLs or logs.
   Publication retries recognize the already-published exact candidate and do not push again.
8. Inspect GitHub CI and manually merge. The platform never automatically merges recovery runs.

Main is rechecked immediately before publication. Main can still advance after that check or after the
branch update: the next reconciliation marks the candidate stale again. Manual GitHub review remains
necessary; this feature does not replace GitHub branch protection or claim an atomic lock on main.
A PR could also close between the pre-write check and push; post-write verification reports that failure.

Recovery does not expand supported languages or repository onboarding policies. It operates on
platform-created `codex/live-<UUID>` branches in the configured repository. It does not adopt external
commits or resolve conflicts in protected dependencies/CI/baseline tests by weakening policy.

One recovery is issued per original run to prevent silent repeated paid attempts. After a successful
recovery, a later stale base can be recovered from that new published run. A failed recovery stays visible
for diagnosis; this milestone does not offer automatic retry or an unbounded conflict-resolution loop.
No branch deletion, automatic GitHub merge, deployment inference, or live paid smoke run is performed.

## API and persistence

- `POST /v1/runs/{id}/pr/refresh`: read-only GitHub operation via the credential-bearing worker.
- `POST /v1/runs/{id}/pr/recover`: `confirmed: true`, `expected_head`, `expected_base` required.
- Existing local-origin/write-header protection applies to both endpoints.
- Migration 8 adds `pr_observations` and `pr_recoveries`; queued run snapshots appear immediately.
- API returns lifecycle data on run lists/details, while Temporal preserves original immutable results.
- Recovery reuses the configured role models; tests fake all model calls and GitHub writes.

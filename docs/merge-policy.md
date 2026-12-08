# Guarded merge policy

Owner decision (2026-12-03): retain manual merge only for current operation. Do not
enable automatic merge or introduce an app-only enforcement fallback without a new
explicit request. Agents prepare and review PRs; a human makes the final merge decision.

Implemented and deployed locally on 2026-12-03 for the configured GitHub repository.
Manual merge remains the default. This is an owner-operated application, not a
multi-tenant authorization system or general repository onboarding service.

## User controls

Open **Merge configuration** in the dashboard. Choose manual or automatic merge;
automatic mode requires explicit acknowledgement and a successful prerequisite check.
Each new run can use the repository default or require manual merge. The plan shows
its frozen merge policy; approving an automatic plan authorizes a guarded merge.
Existing manual runs do not become automatic when the default changes.
While awaiting GitHub checks, **Require manual merge** stops automatic execution.
Once the merge request is executing it cannot be recalled.

Saving policy increments its revision. Pending automatic runs with an older revision
stop before merging, even if the newly selected mode is also automatic. Disabling
automatic merge cannot recall a write already in flight.

## Gates and authority

Independent code and security reviewers supply exact-candidate evidence. A deterministic
controller, rather than another language model, holds merge authority. It requires:

- An approved plan matching the frozen context and still-current automatic policy.
- Passing candidate unit tests, regression tests, lint and both independent reviews.
- Unchanged repository policy, execution image, approved model configuration and base.
- The same open, non-draft PR and candidate SHA in the configured repository.
- Successful GitHub checks and statuses; the required `Baseline tests and container`
  check must be bound to the GitHub Actions app in branch protection.
- Strict up-to-date checks enforced for administrators. Required human reviews must
  dismiss stale approvals. GitHub's human review requirements are never bypassed.

Before the write the controller rechecks authorization and base freshness. The merge
API uses the expected head SHA and a merge commit. Strict server-side protection fences
concurrent base changes. GitHub must permit merge commits and the credential must have
merge access. Repository settings are never weakened automatically.

The workflow waits up to 30 minutes for CI/eligibility, checking every 30 seconds.
Conflicts, failed or inconclusive checks, changed context and revoked policy stop it.
Missing or pending checks wait until the deadline. Oversized check-result pages require
manual handling. Automatic conflict repair and merge queue integration are not implemented.

An ambiguous write is read back and reconciled against the exact merge parents; it is
never blindly retried. If confirmation fails, the dashboard shows **merge unconfirmed**
and the operator must inspect GitHub. Confirmed merge does not claim deployment success;
the repository's existing pipeline owns deployment.

## GitHub prerequisites and current validation

Follow [GitHub setup](github-setup.md) for the complete operator procedure. The signed-in
settings page also confirms that branch rules will not be enforced on the current private
repository without a supported account/organization arrangement. This is an additional
blocker beyond token permissions; no account upgrade or visibility change was performed.

In addition to existing Contents/Pull requests write access, the token needs read access
to Checks, Commit statuses and Administration. Configure the branch protection described
above and use **Check prerequisites**. The application does not modify token permissions.
Rulesets alone are not currently accepted by this branch-protection adapter.

The deployed read-only prerequisite check currently returns HTTP 403. This does not
identify the missing permission conclusively; verify token access and branch protection.
Automatic mode remains disabled. No live autonomous merge was performed in this validation.

Validation completed:

- 208 backend tests and Ruff passed.
- 16 browser tests passed, including policy acknowledgement, prerequisite errors,
  per-run manual override and truthful merge/deployment status.
- Real Temporal fixture workflows passed automatic success, policy revocation,
  ambiguous write, cancellation, manual override and worker restart recovery.
- Docker images built, database migration applied and local services restarted.
- Deployed policy endpoint confirmed revision 0/manual; deployed prerequisite check
  returned the safe blocked response above without changing repository permissions.

Fixture tests validate controller behavior and orchestration, not production GitHub
permissions. A live automatic run remains a separate acceptance test after prerequisites
are configured. Broader enterprise work includes authenticated actors, RBAC, audit identity,
repository onboarding and operational recovery guarantees.

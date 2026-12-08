# GitHub setup for guarded automatic merge

## Scope

These instructions describe the current implementation: one configured repository,
a fine-grained personal access token, classic branch protection, and merge commits.
General repository onboarding, GitHub App installation, ruleset-only validation and
merge queues are future work. Manual merge remains the default.

## 1. Verify GitHub can enforce protection

Before granting additional token permissions, open repository **Settings → Branches →
Add classic branch protection rule**. Check for account-plan restrictions. A saved rule
is not sufficient if GitHub says the rule will not be enforced.

Observed on 2026-12-03 for the private `example/task-tracker-pilot` repository:
GitHub displays: “Your rules won't be enforced on this private repository until you”
move to a GitHub Team or Enterprise organization account.

Therefore this repository currently cannot satisfy the platform's automatic-merge
prerequisites. The owner must choose a supported private-repository account/organization
arrangement, or continue with manual merge. Confirm availability and pricing in GitHub
before purchasing or transferring. Do not make private source public just to unlock
branch protection. Do not enable automatic merge against unenforced rules.

## 2. Configure the integration token

In GitHub account **Settings → Developer settings → Personal access tokens →
Fine-grained tokens**, edit the token used by the platform. Restrict repository access
to the intended repository and set these repository permissions:

| Permission | Access | Purpose |
| --- | --- | --- |
| Metadata | Read | Identify repository and capabilities |
| Contents | Read and write | Read source, create branches/commits, merge verified PRs |
| Pull requests | Read and write | Publish and inspect PRs |
| Issues | Read | Read requirements from tickets |
| Checks | Read | Verify exact-candidate GitHub checks |
| Commit statuses | Read | Verify commit status results |
| Administration | Read | Inspect branch protection |

Administration **write** is not required for normal runtime. Configure protection
through an authorized repository administrator. Keep permissions restricted; do not
use a full-account token as a workaround for a failed capability check. Organization
approval may be required by that organization's policies.

Keep credentials out of chat, source control and documentation. The local deployment
loads `LIVE_GITHUB_TOKEN` from `.secrets/live.env`. Editing an existing token's
permissions normally retains its value; replacing the token requires updating the
secret and recreating the live worker so it reloads the environment. Never print the
secret or rendered Compose configuration during troubleshooting.

## 3. Configure enforced branch protection

In repository **Settings → Branches**, create or update the classic rule for `main`:

1. Require a pull request before merging.
2. Require status checks to pass before merging.
3. Require branches to be up to date before merging (strict checks).
4. Select `Baseline tests and container` and bind the expected source to GitHub Actions.
   Run the repository's trusted CI first if the check is not available for selection.
5. Enable **Do not allow bypassing the above settings**, including administrators.
6. Keep force pushes and branch deletion disabled.
7. If human approvals are required, dismiss stale approvals when new commits are pushed.
   The platform respects required human approvals; an AI review cannot substitute for them.
8. Allow merge commits in repository general settings. The current controller uses
   merge commits and does not support a linear-history-only policy.

Preserve any existing stronger organization requirements. Do not remove required human
reviews merely to make automation pass. Rulesets may be GitHub's preferred configuration,
but the current platform adapter requires classic branch-protection evidence and cannot
validate a ruleset-only installation.

## 4. Verify before enabling

Open the platform dashboard → **Merge configuration → Check prerequisites**.
Only after this passes, select automatic mode, acknowledge authorization and save.
A prerequisite pass is not proof that a future merge will succeed: the controller
rechecks evidence, policy, GitHub CI, base/head freshness and eligibility at execution.

For a first acceptance run, use a small reversible ticket. Review and approve its plan,
observe the PR and required CI, then confirm the dashboard's merge SHA matches GitHub.
The existing deployment pipeline runs separately. A confirmed merge is not a claim
that deployment succeeded.

To keep a particular change under human control, choose **manual merge** at intake or
**Require manual merge** while waiting for checks. A merge request already sent cannot
be recalled. Policy changes stop pending automatic runs with older policy revisions.

## Troubleshooting

| Symptom | Interpretation and action |
| --- | --- |
| Protection endpoint: 403, token not accessible | Verify Administration read permission and organization approval |
| Check-runs endpoint: 403 | Verify Checks read permission |
| Commit status endpoint: 403 | Verify Commit statuses read permission |
| Unprotected branch or unenforced-rule warning | Configure enforced protection on a supported account plan |
| Required check missing | Run trusted CI; select the correct check and GitHub Actions source |
| Waiting for eligibility | Inspect required human reviews, pending checks and GitHub mergeability |
| Candidate/base changed | Rebuild, retest and independently review a new candidate |
| Merge unconfirmed | Inspect GitHub before taking another action; never blindly retry the write |

## Current verification record

Read-only API checks confirmed repository access and merge commits enabled. There are
no open issues or PRs. `main` reports `protected: false`. Protection, check-runs and
commit-status reads each return 403 with “Resource not accessible by personal access
token.” The signed-in GitHub settings page independently confirmed the private-repository
plan restriction described above.

No token permissions, billing plan, repository visibility or branch rules were changed.
No ineffective protection rule was saved. Automatic merge remains disabled. Complete
the account-plan decision before enabling broader token reads and validating again.

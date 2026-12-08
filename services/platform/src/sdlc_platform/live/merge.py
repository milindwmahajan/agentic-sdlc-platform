"""Deterministic merge controller. Models never receive merge credentials or authority."""

from urllib.parse import quote

from ..storage import get_merge_policy
from .catalog import validate_run_configuration
from .policy import GateError, profile, verify_evidence
from .providers import GitHub
from .sandbox import image_id

REQUIRED_CHECK = "Baseline tests and container"


def validate_protection(g):
    protection = g.call("GET", "branches/" + quote(profile()["branch"], safe="") + "/protection")
    checks = protection.get("required_status_checks") or {}
    if not checks.get("strict") or not protection.get("enforce_admins", {}).get("enabled"):
        raise GateError("Automatic merge requires up-to-date branch checks enforced for administrators")
    reviews = protection.get("required_pull_request_reviews") or {}
    if reviews.get("required_approving_review_count", 0) and not reviews.get("dismiss_stale_reviews"):
        raise GateError("Human review requirements must dismiss stale approvals when code changes")
    required = checks.get("checks", [])
    # Bind the required check to an app, not an arbitrary status with the same name.
    if not any(
        c.get("context") == REQUIRED_CHECK and isinstance(c.get("app_id"), int) and c["app_id"] > 0
        for c in required
    ):
        raise GateError(
            "Bind the required Baseline tests and container check to GitHub Actions in branch protection"
        )
    return {c["app_id"] for c in required if c.get("context") == REQUIRED_CHECK}


def capability():
    try:
        with GitHub() as g:
            ids = validate_protection(g)
            base = g.base()
            g.call("GET", f"commits/{base['sha']}/check-runs?per_page=100&filter=latest")
            g.call("GET", f"commits/{base['sha']}/status?per_page=100")
            repo = g.client.get(f"/repos/{g.repo}")
            if repo.status_code != 200 or not repo.json().get("permissions", {}).get("push"):
                raise GateError("Repository write access is required for automatic merge")
        return {
            "ready": True,
            "reason": "Protection and check-read prerequisites verified; GitHub enforces merge permissions at execution.",
            "check_app_ids": sorted(ids),
        }
    except GateError as exc:
        return {
            "ready": False,
            "reason": str(exc)
            + ". Check token read permissions for Checks, Commit statuses and Administration, plus strict branch protection. No permissions were changed.",
        }


def reconcile(g, request, pr):
    if not pr.get("merged"):
        return None
    sha = request["candidate"]
    commit = g.call("GET", "git/commits/" + pr["merge_commit_sha"])
    parents = {p["sha"] for p in commit.get("parents", [])}
    if pr["head"]["sha"] != sha or parents != {sha, request["context"]["base"]["sha"]}:
        raise GateError(
            "PR was merged externally or with a different base/head; inspect GitHub before continuing"
        )
    return {"status": "merged", "sha": pr["merge_commit_sha"], "candidate": sha, "reconciled": True}


def inspect(g, request):
    context, sha = request["context"], request["candidate"]
    pr = g.call("GET", f"pulls/{request['pr']['number']}")
    merged = reconcile(g, request, pr)
    if merged:
        return merged
    authorized = context.get("merge_policy", {})
    current = get_merge_policy()
    if authorized.get("mode") != "automatic" or current != authorized:
        raise GateError(
            "Automatic merge policy was revoked or changed; merge manually or start a newly approved run"
        )
    if context["profile"] != profile():
        raise GateError("Repository policy changed; automatic merge stopped")
    if context["image"] != image_id():
        raise GateError("Approved execution image changed; automatic merge stopped")
    validate_run_configuration(context["model_config"])
    if not verify_evidence(request["evidence"], sha):
        raise GateError("Exact-candidate tests and independent reviews are required before merge")
    if request.get("approved_plan") != request.get("plan_digest") or not request.get("approved_plan"):
        raise GateError("Merge lacks current plan authorization")
    from .task_contracts import approval_digest

    if approval_digest(context) != request["approved_plan"]:
        raise GateError("Merge context differs from the approved plan")
    if (
        pr.get("state") != "open"
        or pr.get("draft")
        or pr["head"]["sha"] != sha
        or pr["base"]["ref"] != profile()["branch"]
        or pr["base"]["repo"]["full_name"] != g.repo
        or pr["head"]["repo"]["full_name"] != g.repo
    ):
        raise GateError("PR state, repository or head differs from the approved candidate")
    g.fresh(context)
    allowed_apps = validate_protection(g)
    checks = g.call("GET", f"commits/{sha}/check-runs?per_page=100&filter=latest")
    statuses = g.call("GET", f"commits/{sha}/status?per_page=100")
    runs = checks.get("check_runs", [])
    old_statuses = statuses.get("statuses", [])
    if checks.get("total_count", 0) > len(runs) or statuses.get("total_count", 0) > len(old_statuses):
        raise GateError("CI results exceed the supported page; manual review required")
    if any(c.get("head_sha") != sha for c in runs):
        raise GateError("CI check is not bound to the approved candidate")
    required = [
        c
        for c in runs
        if c.get("name") == REQUIRED_CHECK
        and c.get("app", {}).get("id") in allowed_apps
        and c.get("app", {}).get("slug") == "github-actions"
    ]
    if any(c.get("status") == "completed" and c.get("conclusion") != "success" for c in runs):
        raise GateError("GitHub check failed, skipped, cancelled or inconclusive; automatic merge stopped")
    if any(c.get("state") in {"failure", "error"} for c in old_statuses):
        raise GateError("GitHub commit status failed; automatic merge stopped")
    if (
        not required
        or any(c.get("status") != "completed" for c in runs)
        or any(c.get("state") != "success" for c in old_statuses)
    ):
        return {"status": "waiting", "reason": "Waiting for all trusted GitHub checks and statuses"}
    if pr.get("mergeable") is False:
        raise GateError("PR conflicts with main; update and reverify before merging")
    if pr.get("mergeable") is not True or pr.get("mergeable_state") != "clean":
        return {
            "status": "waiting",
            "reason": "Waiting for GitHub merge eligibility, including required human reviews",
        }
    return {"status": "eligible", "candidate": sha}


def check_merge(request):
    with GitHub() as g:
        return inspect(g, request)


def execute_merge(request):
    with GitHub() as g:
        state = inspect(g, request)
        if state["status"] != "eligible":
            return state
        # Strict protection (including admins) is required to fence concurrent base
        # movement server-side. The REST sha precondition separately fences PR head.
        if get_merge_policy() != request["context"]["merge_policy"]:
            raise GateError("Merge policy revoked immediately before execution")
        g.fresh(request["context"])
        try:
            result = g.call(
                "PUT",
                f"pulls/{request['pr']['number']}/merge",
                {
                    "sha": request["candidate"],
                    "merge_method": "merge",
                    "commit_title": "Merge verified SDLC change",
                },
            )
        except Exception:  # noqa: BLE001 -- reconcile all ambiguous write failures
            # Never blindly retry a write after a timeout/ambiguous response.
            pr = g.call("GET", f"pulls/{request['pr']['number']}")
            reconciled = reconcile(g, request, pr)
            if reconciled:
                return reconciled
            raise GateError("Merge outcome unconfirmed; inspect GitHub before retrying") from None
        if result.get("merged") is not True:
            raise GateError("GitHub rejected the merge; no protections were bypassed")
        return {"status": "merged", "sha": result["sha"], "candidate": request["candidate"]}

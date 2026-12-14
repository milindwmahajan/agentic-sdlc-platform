"""Credential-bearing read-only provider operations; never executes model calls."""

from temporalio import activity

from ..live.policy import GateError, profile
from ..live.providers import GitHub
from . import store
from .models import ExternalTicket, readiness
from .providers import PROVIDERS


def github_issues():
    result = []
    with GitHub() as gh:
        for page in range(1, 11):
            values = gh.call("GET", f"issues?state=open&per_page=100&page={page}")
            for issue in values:
                t = PROVIDERS["github"].normalize(
                    {"issue": issue, "repository": {"full_name": gh.repo}}, gh.repo
                )
                if t:
                    result.append(t)
            if len(values) < 100:
                return result
    raise GateError("More than 1,000 issue records; narrow repository scope before enabling intake")


def github_ticket(number):
    with GitHub() as gh:
        issue = gh.call("GET", f"issues/{int(number)}")
        t = PROVIDERS["github"].normalize({"issue": issue, "repository": {"full_name": gh.repo}}, gh.repo)
        if not t:
            raise GateError("Select an issue, not a pull request")
        return t


def fresh_ticket(value):
    t = ExternalTicket(**value)
    from ..backlog.dependencies import gate_ticket

    t = gate_ticket(t)
    if t.repository != profile()["repository"]:
        raise GateError("Ticket repository differs from execution profile")
    if t.provider == "backlog":
        from ..backlog.models import as_ticket
        from ..backlog.store import Conflict, approved, get

        try:
            item = get(t.backlog_item_id)
            approved(item, t.approved_revision)
        except Conflict as exc:
            raise GateError(str(exc)) from None
        latest = as_ticket(item)
        if latest.content_digest != t.content_digest:
            raise GateError("Backlog revision changed; approve a new ticket version")
        return latest
    latest = (
        github_ticket(t.external_id)
        if t.provider == "github"
        else ExternalTicket(**(store.latest(value) or value))
    )
    if latest.content_digest != t.content_digest or not latest.open:
        raise GateError("Ticket changed or closed; select its latest version and approve a new plan")
    return gate_ticket(latest)


@activity.defn
async def ticket_operation(request: dict) -> dict:
    import asyncio

    return await asyncio.to_thread(operation, request)


def operation(request):
    from ..auth import actor
    from ..repositories.context import scope

    token = actor.set(request.get("_actor"))
    try:
        with scope(request.get("_repository_profile")):
            return scoped_operation(request)
    finally:
        actor.reset(token)


def scoped_operation(request):
    try:
        if request["action"] == "pr_reconcile":
            from ..prs.reconcile import reconcile

            return reconcile(
                request["run_id"], request["number"], request["expected_head"], request["expected_revision"]
            )
        if request["action"] == "repository_doctor":
            from ..repositories.doctor import discover, run

            if request.get("discover_only"):
                return discover(request["slug"], request["revision"])

            return run(
                request["slug"],
                request["revision"],
                request.get("baseline", True),
                **({"use_configured_runtime": True} if request.get("use_configured_runtime") else {}),
            )
        if request["action"] in ("pr_refresh", "pr_recover", "run_retry"):
            from ..prs.service import refresh, request_recovery, request_retry

            if request["action"] == "pr_refresh":
                return refresh(request["run_id"])
            if request["action"] == "run_retry":
                return request_retry(request["run_id"], request["expected_revision"])
            return request_recovery(request["run_id"], request["expected_head"], request["expected_base"])
        if request["action"] == "browse":
            items = github_issues()
            existing = store.list_intakes()
            return {
                "issues": [
                    {
                        **t.model_dump(),
                        "readiness": readiness(t),
                        "existing_run": next(
                            (
                                r
                                for r in existing
                                if r["ticket"]["provider"] == t.provider
                                and r["ticket"]["external_id"] == t.external_id
                                and r["ticket"]["content_digest"] == t.content_digest
                            ),
                            None,
                        ),
                    }
                    for t in items
                ],
                "repository": profile()["repository"],
            }
        t = github_ticket(request["number"])
        if request["action"] != "import_start" and t.content_digest != request["content_digest"]:
            return {"error": "Ticket changed since selection; browse again before starting"}
        return store.observe(t, "manual")
    except GateError as exc:
        return {"error": str(exc)}

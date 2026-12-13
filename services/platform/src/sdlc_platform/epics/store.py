"""Revision-bound epic proposals, pre-mortem approval, and atomic ticket creation."""

from uuid import NAMESPACE_URL, uuid4, uuid5

from psycopg.types.json import Jsonb

from ..backlog import store as backlog
from ..backlog.models import check
from ..governance import attribution, record
from ..repositories.context import current, selected
from ..storage import connection
from ..tickets.models import fingerprint
from .models import Goal, Proposal


def migrate(c):
    c.execute("INSERT INTO schema_versions VALUES (13) ON CONFLICT DO NOTHING")
    c.execute("CREATE TABLE IF NOT EXISTS epics(id text PRIMARY KEY,payload jsonb NOT NULL)")
    c.execute(
        "CREATE TABLE IF NOT EXISTS epic_versions(id text NOT NULL,revision int NOT NULL,payload jsonb NOT NULL,PRIMARY KEY(id,revision))"
    )


def get(c, key):
    row = c.execute("SELECT payload FROM epics WHERE id=%s", (key,)).fetchone()
    if not row or (selected() and row[0]["repository"] != selected()):
        raise backlog.Conflict("Epic not found in this repository")
    return row[0]


def put(c, e):
    e["updated_at"] = backlog.now()
    e["content_digest"] = fingerprint([e["goal"], e["proposal"]])
    c.execute(
        "INSERT INTO epics VALUES(%s,%s) ON CONFLICT(id) DO UPDATE SET payload=excluded.payload",
        (e["id"], Jsonb(e)),
    )
    c.execute(
        "INSERT INTO epic_versions VALUES(%s,%s,%s) ON CONFLICT(id,revision) DO UPDATE SET payload=excluded.payload WHERE epic_versions.payload->>'approved_revision' IS NULL",
        (e["id"], e["revision"], Jsonb(e)),
    )
    return e


def listing(repository):
    with connection() as c:
        values = [
            r[0]
            for r in c.execute(
                "SELECT payload FROM epics WHERE payload->>'repository'=%s ORDER BY payload->>'updated_at' DESC",
                (repository,),
            )
        ]
        for e in values:
            delivery = c.execute("SELECT payload FROM epic_delivery WHERE id=%s", (e["id"],)).fetchone()
            e["delivery"] = delivery[0] if delivery else {"state": "open", "revision": 0}
            job = c.execute(
                "SELECT id,status,result FROM backlog_jobs WHERE kind='epic_ai' AND payload->>'epic_id'=%s ORDER BY created_at DESC LIMIT 1",
                (e["id"],),
            ).fetchone()
            if job:
                e["operation"] = {
                    "id": job[0],
                    "status": job[1],
                    "message": (job[2] or {}).get("message", ""),
                }
        return values


def create(goal, repository, request_id=None):
    with connection() as c:
        key = str(uuid4())
        if request_id:
            backlog.locked(c)
            key = str(uuid5(NAMESPACE_URL, f"sdlc:epic:{repository}:{request_id}"))
            row = c.execute("SELECT payload FROM epics WHERE id=%s", (key,)).fetchone()
            if row:
                saved = row[0]
                if saved["repository"] != repository or saved["goal"] != Goal(**goal).model_dump():
                    raise backlog.Conflict("This save key belongs to a different goal. Reload your epic.")
                return saved
        e = {
            "id": key,
            "repository": repository,
            "goal": Goal(**goal).model_dump(),
            "proposal": Proposal().model_dump(),
            "revision": 1,
            "state": "draft",
            "rounds": 0,
            "answers": [],
            "approved_revision": None,
            "approved_digest": None,
            "items": [],
        }
        result = put(c, e)
        record(c, "epic:" + e["id"], "create", {"revision": 1})
        return result


def editable(c, e, revision):
    from ..product_owner import ensure_open

    ensure_open(c, e["id"])
    if e["revision"] != revision:
        raise backlog.Conflict("Epic changed; refresh before continuing")
    if e["state"] == "materialized":
        raise backlog.Conflict(
            "Tickets already created; edit their individual revisions or create a follow-up epic"
        )
    if c.execute(
        "SELECT 1 FROM backlog_jobs WHERE kind='epic_ai' AND payload->>'epic_id'=%s AND status IN ('pending','running')",
        (e["id"],),
    ).fetchone():
        raise backlog.Conflict("Epic generation is in progress or unconfirmed; do not repeat a paid request")


def ready(e):
    p = Proposal(**e["proposal"])
    if p.questions or not p.tickets:
        raise backlog.Conflict("Resolve clarification questions and propose at least one ticket")
    if not p.risks:
        raise backlog.Conflict("Add a pre-mortem with failure, mitigation, verification and owner")
    for t in p.tickets:
        fake = {
            "id": t.key,
            "revision": 1,
            "repository": e["repository"],
            "updated_at": backlog.now(),
            "draft": t.draft.model_dump(),
        }
        if not check(fake)["ready"]:
            raise backlog.Conflict(
                f"Ticket {t.key} does not pass readiness; resolve its questions and acceptance criteria"
            )


def change(key, revision, action, goal=None, proposal=None, confirmed=False):
    with connection() as c:
        backlog.locked(c)
        e = get(c, key)
        editable(c, e, revision)
        if action == "edit":
            e.update(
                goal=Goal(**goal).model_dump(),
                proposal=Proposal(**proposal).model_dump(),
                revision=revision + 1,
                approved_revision=None,
                approved_digest=None,
            )
            e.pop("approval", None)
            e["state"] = "needs_clarification" if e["proposal"]["questions"] else "draft"
        elif action == "ready":
            ready(e)
            e["state"] = "ready_for_approval"
        elif action == "approve":
            ready(e)
            if e["state"] != "ready_for_approval" or not confirmed:
                raise backlog.Conflict(
                    "Review ticket scope, dependencies and pre-mortem, then explicitly confirm approval"
                )
            e.update(
                state="approved",
                approved_revision=revision,
                approved_digest=e["content_digest"],
                approval=attribution(),
            )
        elif action == "archive":
            e.update(state="archived", approved_revision=None, approved_digest=None)
        else:
            raise backlog.Conflict("Unknown epic action")
        result = put(c, e)
        record(c, "epic:" + key, action, {"revision": e["revision"], "digest": e["content_digest"]})
        return result


def materialize(key, revision):
    with connection() as c:
        backlog.locked(c)
        e = get(c, key)
        if e["state"] == "materialized" and e["approved_revision"] == revision:
            return e
        editable(c, e, revision)
        if (
            e["state"] != "approved"
            or e["approved_revision"] != revision
            or e["approved_digest"] != e["content_digest"]
        ):
            raise backlog.Conflict("Approve the exact epic breakdown before creating tickets")
        ready(e)
        proposal_obj = Proposal(**e["proposal"])
        proposed = proposal_obj.tickets
        created = {t.key: backlog.new_item(c, t.draft.model_dump(), e["repository"]) for t in proposed}
        for t in proposed:
            i = created[t.key]
            i.pop("readiness", None)
            i.update(
                epic_id=key,
                epic_revision=revision,
                epic_scope={
                    "revision": revision,
                    "current_key": t.key,
                    "siblings": proposal_obj.related_scope(t.key),
                },
                priority=t.priority,
                sequence=t.sequence,
                schedule_revision=0,
            )
            matching_risks = [
                r.model_dump()
                for r in proposal_obj.risks
                if (r.affects and t.key in r.affects) or (not r.affects and r.severity == "high")
            ]
            if matching_risks:
                i["epic_risks"] = matching_risks
            i["draft"]["blocked_by"] = [
                {"item_id": created[d.key]["id"], "revision": 1, "reason": d.reason} for d in t.blocked_by
            ]
            if not check(i)["ready"]:
                raise backlog.Conflict(
                    "Materialized ticket exceeds readiness limits; shorten its scope or dependency reasons"
                )
            # One explicit human epic approval covers these exact proposed tickets.
            i.update(
                state="approved",
                approved_revision=1,
                approved_digest=fingerprint(i["draft"]),
                approval=e["approval"],
            )
            backlog.write(c, i)
            record(
                c,
                "backlog:" + i["id"],
                "epic_ticket_approved",
                {"epic_id": key, "epic_revision": revision, "digest": i["approved_digest"]},
            )
        e.update(state="materialized", items=[i["id"] for i in created.values()])
        put(c, e)
        record(c, "epic:" + key, "materialize", {"revision": revision, "items": e["items"]})
        return e


def generate(key, revision, request_id, answer, paid):
    if not paid:
        raise backlog.Conflict("Explicit paid drafting acknowledgement required")
    with connection() as c:
        backlog.locked(c)
        e = get(c, key)
        digest = fingerprint([key, revision, answer])
        job_id = "epic-ai-" + request_id
        old = c.execute("SELECT payload,status FROM backlog_jobs WHERE id=%s", (job_id,)).fetchone()
        if old:
            if old[0]["request_digest"] != digest or old[0]["repository"] != e["repository"]:
                raise backlog.Conflict("Request key reused with different input")
            return {"id": job_id, "status": old[1]}
        editable(c, e, revision)
        if e.get("generated"):
            if e["rounds"] >= 3 or not answer.strip():
                raise backlog.Conflict(
                    "Provide answers; at most three clarification rounds are allowed. Manual editing remains available."
                )
            e["rounds"] += 1
        if answer.strip():
            e["answers"].append(answer.strip())
        e["generated"] = True
        e.update(revision=revision + 1, state="drafting", approved_revision=None, approved_digest=None)
        e.pop("approval", None)
        e.pop("last_error", None)
        put(c, e)
        payload = {**e, "epic_id": key, "request_digest": digest, "_repository_profile": current.get()}
        c.execute(
            "INSERT INTO backlog_jobs(id,kind,payload) VALUES(%s,'epic_ai',%s)", (job_id, Jsonb(payload))
        )
        record(c, "epic:" + key, "generate", {"revision": e["revision"], "job_id": job_id})
        return {"id": job_id, "status": "pending"}


def finish(job, proposal, evidence):
    value = Proposal(**proposal).model_dump()
    with connection() as c:
        backlog.locked(c)
        e = get(c, job["payload"]["epic_id"])
        if e["revision"] != job["payload"]["revision"] or e["state"] != "drafting":
            raise backlog.Conflict("Stale epic generation result refused")
        e.update(
            proposal=value,
            revision=e["revision"] + 1,
            state="needs_clarification" if value["questions"] else "draft",
            generation_evidence=evidence,
        )
        e.pop("last_error", None)
        put(c, e)
        c.execute(
            "UPDATE backlog_jobs SET status='completed',result=%s WHERE id=%s",
            (
                Jsonb(
                    {
                        "message": "Proposal and pre-mortem require human review. No tickets or runs were created.",
                        **evidence,
                    }
                ),
                job["id"],
            ),
        )


def delivery_costs(repository):
    """Count each live snapshot once, including retries and superseded ticket revisions."""
    from ..analytics_pricing import run_cost

    costs = {}
    with connection() as c:
        rows = c.execute(
            """SELECT b.id, s.payload->'model_usage', s.payload->'spent',
                      s.payload->'discussion_spent', s.payload->'reserved'
               FROM run_snapshots s JOIN backlog_items b ON b.id=s.payload->>'backlog_item_id'
               WHERE b.payload->>'repository'=%s AND s.payload->>'repository'=%s
                 AND s.payload->>'mode'='live' AND b.payload->>'epic_id' IS NOT NULL""",
            (repository, repository),
        )
        for key, usage, spent, discussion, reserved in rows:
            entry = costs.setdefault(key, {"attempts": 0, "priced": 0, "estimated_usd": 0.0})
            entry["attempts"] += 1
            estimate = run_cost(
                {
                    "model_usage": usage,
                    "spent": spent or 0,
                    "discussion_spent": discussion or 0,
                    "reserved": reserved,
                }
            )
            if estimate is not None:
                entry["priced"] += 1
                entry["estimated_usd"] += estimate
    return costs

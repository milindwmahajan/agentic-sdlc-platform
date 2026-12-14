from datetime import UTC, datetime
from uuid import uuid4

from psycopg.types.json import Jsonb

from ..repositories.context import current as repository_current
from ..storage import connection
from ..tickets.models import fingerprint
from .models import Draft, as_ticket, check


class Conflict(ValueError):
    pass


def migrate(c):
    c.execute("CREATE TABLE IF NOT EXISTS backlog_items(id text PRIMARY KEY,payload jsonb NOT NULL)")
    c.execute("""CREATE TABLE IF NOT EXISTS backlog_versions(item_id text NOT NULL,revision integer NOT NULL,
        payload jsonb NOT NULL,PRIMARY KEY(item_id,revision))""")
    c.execute("""CREATE TABLE IF NOT EXISTS backlog_sessions(id text PRIMARY KEY,payload jsonb NOT NULL)""")
    c.execute("""CREATE TABLE IF NOT EXISTS backlog_jobs(id text PRIMARY KEY,kind text NOT NULL,payload jsonb NOT NULL,
        status text NOT NULL DEFAULT 'pending',result jsonb, lease_until timestamptz,
        created_at timestamptz NOT NULL DEFAULT now())""")
    c.execute(
        "CREATE TABLE IF NOT EXISTS backlog_requests(id text PRIMARY KEY,digest text NOT NULL,result jsonb NOT NULL)"
    )
    c.execute("""CREATE TABLE IF NOT EXISTS backlog_issue_links (
        repository text NOT NULL, issue_number text NOT NULL, item_id text NOT NULL,
        revision int NOT NULL, PRIMARY KEY(repository,issue_number))""")
    c.execute("""INSERT INTO backlog_issue_links SELECT payload->>'repository',
        payload->'issue'->>'number', id, (payload->>'revision')::int FROM backlog_items
        WHERE payload->'issue'->>'number' IS NOT NULL ON CONFLICT DO NOTHING""")
    c.execute("""INSERT INTO backlog_issue_links SELECT b.payload->>'repository',
        h->'issue'->>'number', b.id, (h->>'revision')::int FROM backlog_items b,
        jsonb_array_elements(COALESCE(b.payload->'history','[]'::jsonb)) h
        WHERE h->'issue'->>'number' IS NOT NULL ON CONFLICT DO NOTHING""")
    from ..epics.store import migrate as migrate_epics

    migrate_epics(c)
    c.execute("INSERT INTO schema_versions VALUES (7) ON CONFLICT DO NOTHING")


def now():
    return datetime.now(UTC).isoformat()


def locked(c):
    c.execute("SELECT pg_advisory_xact_lock(7392406)")


def write(c, item):
    item["updated_at"] = now()
    item["content_digest"] = fingerprint(item["draft"])
    c.execute(
        "INSERT INTO backlog_items VALUES(%s,%s) ON CONFLICT(id) DO UPDATE SET payload=excluded.payload",
        (item["id"], Jsonb(item)),
    )
    c.execute(
        "INSERT INTO backlog_versions VALUES(%s,%s,%s) ON CONFLICT(item_id,revision) DO UPDATE SET payload=excluded.payload WHERE backlog_versions.payload->>'approved_revision' IS NULL",
        (item["id"], item["revision"], Jsonb(item)),
    )
    return {**item, "readiness": check(item)}


def new_item(c, draft, repository, session=None):
    d = Draft(**draft).model_dump()
    item = {
        "id": str(uuid4()),
        "repository": repository,
        "revision": 1,
        "draft": d,
        "approved_revision": None,
        "approved_digest": None,
        "state": "needs_clarification" if d["questions"] else "draft",
        "session_id": session,
        "history": [],
        "updated_at": now(),
    }
    from .dependencies import validate

    validate(c, item)
    return write(c, item)


def create(draft, repository):
    with connection() as c:
        return new_item(c, draft, repository)


def get(item_id, c=None):
    if c is None:
        with connection() as db:
            return get(item_id, db)
    row = c.execute("SELECT payload FROM backlog_items WHERE id=%s", (item_id,)).fetchone()
    if not row:
        raise Conflict("Backlog item not found")
    from ..repositories.context import selected

    if selected() and row[0]["repository"] != selected():
        raise Conflict("Backlog item belongs to another repository")
    return row[0]


def listing(query="", cursor=None, limit=200):
    import base64
    import json

    from ..repositories.context import selected
    from .dependencies import with_delivery

    repo = selected()
    after_time, after_id = None, None
    if cursor:
        try:
            value = json.loads(base64.urlsafe_b64decode(cursor.encode()))
            if value["repository"] != repo or value["query"] != query:
                raise ValueError()
            after_time, after_id = value["time"], value["id"]
            if not isinstance(after_time, str) or not isinstance(after_id, str):
                raise TypeError()
        except (ValueError, KeyError, TypeError):
            raise Conflict("Invalid backlog cursor; refresh the list") from None
    if not 1 <= limit <= 200 or len(query) > 200:
        raise Conflict("Invalid backlog page size or search")
    with connection() as c:
        where = """(%s::text IS NULL OR payload->>'repository'=%s)
            AND (%s='' OR strpos(lower(concat_ws(' ',payload->'draft'->>'title',payload->'draft'->>'requirement',payload->>'state')),lower(%s))>0)"""
        params = (repo, repo, query, query)
        total = c.execute("SELECT count(*) FROM backlog_items WHERE " + where, params).fetchone()[0]
        items = [
            r[0]
            for r in c.execute(
                "SELECT payload FROM backlog_items WHERE "
                + where
                + """
            AND (%s::text IS NULL OR (payload->>'updated_at',id)<(%s,%s))
            ORDER BY payload->>'updated_at' DESC,id DESC LIMIT %s""",
                (*params, after_time, after_time, after_id, limit + 1),
            )
        ]
        has_more = len(items) > limit
        items = items[:limit]
        next_cursor = (
            base64.urlsafe_b64encode(
                json.dumps(
                    {
                        "repository": repo,
                        "query": query,
                        "time": items[-1]["updated_at"],
                        "id": items[-1]["id"],
                    }
                ).encode()
            ).decode()
            if has_more
            else None
        )
        jobs = [
            {"id": r[0], "kind": r[1], "status": r[2], "result": r[3]}
            for r in c.execute(
                "SELECT id,kind,status,result FROM backlog_jobs WHERE (%s::text IS NULL OR COALESCE(payload->>'repository',payload->'ticket'->>'repository')=%s) ORDER BY created_at DESC LIMIT 50",
                (repo, repo),
            )
        ]
        sessions = [
            r[0]
            for r in c.execute(
                "SELECT payload FROM backlog_sessions WHERE (%s::text IS NULL OR payload->>'repository'=%s) ORDER BY id LIMIT 100",
                (repo, repo),
            )
        ]
    return {
        "items": with_delivery([{**i, "readiness": check(i)} for i in items]),
        "page": {"total": total, "has_more": has_more, "next_cursor": next_cursor},
        "jobs": jobs,
        "sessions": sessions,
    }


def change(item_id, revision, action, draft=None):
    with connection() as c:
        locked(c)
        i = get(item_id, c)
        from ..product_owner import ensure_open

        ensure_open(c, i.get("epic_id"))
        if i["revision"] != revision:
            raise Conflict("Item changed; refresh before continuing")
        if c.execute(
            "SELECT 1 FROM backlog_jobs WHERE kind='publish' AND payload->>'item_id'=%s AND status IN ('pending','running','uncertain')",
            (item_id,),
        ).fetchone():
            raise Conflict("Publication is in flight or unconfirmed; reconcile it before editing")
        if action == "edit":
            i["history"].append(
                {
                    "revision": revision,
                    "state": i["state"],
                    "digest": i["content_digest"],
                    "issue": i.get("issue"),
                    "run_id": i.get("run_id"),
                }
            )
            i.update(
                draft=Draft(**draft).model_dump(),
                revision=revision + 1,
                approved_revision=None,
                approved_digest=None,
            )
            i.pop("issue", None)
            i.pop("run_id", None)
            i["state"] = "needs_clarification" if i["draft"]["questions"] else "draft"
        elif action == "ready":
            if i["state"] not in {"draft", "needs_clarification"} or not check(i)["ready"]:
                raise Conflict("Resolve questions and readiness findings first")
            i["state"] = "ready_for_approval"
        elif action == "approve":
            if i["state"] != "ready_for_approval" or not check(i)["ready"]:
                raise Conflict("Ticket must be ready for approval")
            from ..governance import attribution

            i.update(
                state="approved",
                approved_revision=revision,
                approved_digest=i["content_digest"],
                approval=attribution(),
            )
        elif action in {"archive", "reject"}:
            i["state"] = "archived" if action == "archive" else "rejected"
            i.update(approved_revision=None, approved_digest=None)
        else:
            raise Conflict("Unknown backlog action")
        from ..governance import record

        if action != "approve" and i.get("approved_revision") is None:
            i.pop("approval", None)
        from .dependencies import validate

        if action in {"edit", "ready", "approve"}:
            validate(c, i)
        result = write(c, i)
        record(
            c,
            "backlog:" + item_id,
            action,
            {"revision": result["revision"], "digest": result["content_digest"]},
        )
        return result


def approved(i, revision):
    if (
        i["revision"] != revision
        or i["approved_revision"] != revision
        or i["approved_digest"] != i["content_digest"]
        or not check(i)["ready"]
    ):
        raise Conflict("This exact ticket revision requires approval")
    if i["state"] not in {"approved", "published", "sent_to_sdlc"}:
        raise Conflict("Ticket is not approved")


def handoff(item_id, revision, expected_plan_approval_mode=None):
    from ..repositories.context import plan_approval_mode
    from ..tickets.store import _observe

    with connection() as c:
        locked(c)
        i = get(item_id, c)
        from ..product_owner import ensure_open

        ensure_open(c, i.get("epic_id"))
        approved(i, revision)
        if i["state"] == "sent_to_sdlc":
            return {"id": i["run_id"], "outcome": "duplicate_ticket"}
        if expected_plan_approval_mode and expected_plan_approval_mode != plan_approval_mode():
            raise Conflict("Plan approval policy changed; refresh and review the paid handoff.")
        from .dependencies import require

        require(c, i)
        if i["state"] == "published":
            raise Conflict("Ticket already published; use its GitHub intake path")
        if c.execute(
            "SELECT 1 FROM backlog_jobs WHERE id=%s AND status NOT IN ('forbidden','failed')",
            (f"publish-{item_id}-{revision}",),
        ).fetchone():
            raise Conflict("Publication was requested; resolve that path before direct handoff")
        c.execute(
            "UPDATE backlog_jobs SET status='superseded' WHERE id=%s AND status IN ('forbidden','failed')",
            (f"publish-{item_id}-{revision}",),
        )
        c.execute("SELECT pg_advisory_xact_lock(7392405)")
        result = _observe(c, as_ticket(i), "manual")
        if not result.get("id"):
            raise Conflict("Ticket readiness failed")
        i.update(state="sent_to_sdlc", run_id=result["id"])
        write(c, i)
        return result


def publish(item_id, revision, mark_ready):
    with connection() as c:
        locked(c)
        i = get(item_id, c)
        from ..product_owner import ensure_open

        ensure_open(c, i.get("epic_id"))
        approved(i, revision)
        from .dependencies import require

        require(c, i)
        if i["state"] == "sent_to_sdlc":
            raise Conflict("This revision was already sent directly to SDLC")
        key = f"publish-{item_id}-{revision}"
        row = c.execute("SELECT payload,status FROM backlog_jobs WHERE id=%s", (key,)).fetchone()
        if row:
            if row[0]["mark_ready"] != mark_ready:
                raise Conflict("Publication options already frozen for this revision")
            if row[1] == "forbidden":
                c.execute("UPDATE backlog_jobs SET status='pending',result=NULL WHERE id=%s", (key,))
            return {"id": key, "status": "pending" if row[1] == "forbidden" else row[1]}
        c.execute(
            "INSERT INTO backlog_jobs(id,kind,payload) VALUES(%s,'publish',%s)",
            (
                key,
                Jsonb(
                    {
                        "_repository_profile": repository_current.get(),
                        "item_id": item_id,
                        "revision": revision,
                        "mark_ready": mark_ready,
                        "ticket": as_ticket(i).model_dump(),
                    }
                ),
            ),
        )
        return {"id": key, "status": "pending"}


def ai_request(idea, repository, session_id=None, answer="", _conn=None):
    if _conn is None:
        with connection() as c:
            return ai_request(idea, repository, session_id, answer, c)
    c = _conn
    if c:
        locked(c)
        if session_id:
            row = c.execute("SELECT payload FROM backlog_sessions WHERE id=%s", (session_id,)).fetchone()
            if not row:
                raise Conflict("Drafting session not found")
            s = row[0]
            if s["repository"] != repository:
                raise Conflict("Clarification session belongs to another repository")
            if s["rounds"] >= 3:
                raise Conflict("Three clarification rounds used; continue editing manually")
            if not answer.strip():
                raise Conflict("Provide clarification answers or refinement instructions")
            if c.execute(
                "SELECT 1 FROM backlog_jobs WHERE payload->>'session_id'=%s AND status IN ('pending','running')",
                (session_id,),
            ).fetchone():
                raise Conflict("This session already has an active drafting request")
            s["rounds"] += 1
            s["answers"].append(answer)
        else:
            s = {"id": str(uuid4()), "idea": idea, "repository": repository, "rounds": 0, "answers": []}
        job_id = f"backlog-ai-{s['id']}-{s['rounds']}"
        c.execute(
            "INSERT INTO backlog_sessions VALUES(%s,%s) ON CONFLICT(id) DO UPDATE SET payload=excluded.payload",
            (s["id"], Jsonb(s)),
        )
        c.execute(
            "INSERT INTO backlog_jobs(id,kind,payload) VALUES(%s,'ai',%s)",
            (job_id, Jsonb({"session_id": s["id"], **s, "_repository_profile": repository_current.get()})),
        )
        return {"id": job_id, "session_id": s["id"], "round": s["rounds"]}


def claim():
    with connection() as c:
        # A crashed paid call is never automatically repeated. Publish recovery is read-only.
        c.execute(
            "UPDATE backlog_jobs SET status='uncertain',result=%s WHERE status='running' AND lease_until<now()",
            (Jsonb({"message": "Operation outcome unconfirmed. No automatic model or publication retry."}),),
        )
        row = c.execute(
            "SELECT id,kind,payload FROM backlog_jobs WHERE status='pending' ORDER BY created_at FOR UPDATE SKIP LOCKED LIMIT 1"
        ).fetchone()
        if not row:
            return None
        c.execute(
            "UPDATE backlog_jobs SET status='running',lease_until=now()+interval '15 minutes' WHERE id=%s",
            (row[0],),
        )
        return {"id": row[0], "kind": row[1], "payload": row[2]}


def finish(job, status, result, drafts=None):
    with connection() as c:
        locked(c)
        if drafts:
            result["items"] = [
                new_item(c, d, job["payload"]["repository"], job["payload"]["session_id"])["id"]
                for d in drafts
            ]
        if status == "completed" and job["kind"] == "publish":
            i = get(job["payload"]["item_id"], c)
            approved(i, job["payload"]["revision"])
            c.execute(
                "INSERT INTO backlog_issue_links VALUES(%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                (i["repository"], str(result["number"]), i["id"], i["revision"]),
            )
            i.update(state="published", issue=result)
            write(c, i)
        if job["kind"] == "epic_ai" and status in {"failed", "uncertain"}:
            from ..epics import store as epics

            e = epics.get(c, job["payload"]["epic_id"])
            if e["revision"] == job["payload"]["revision"]:
                e.update(
                    state="draft",
                    last_error=result.get("message", "Generation failed"),
                    revision=e["revision"] + 1,
                )
                if usage := result.get("usage"):
                    from ..analytics_pricing import recorded_cost_range

                    e.setdefault("rejected_plans", []).append(
                        {
                            "job_id": job["id"],
                            "tokens": (usage.get("usage") or {}).get("total_tokens"),
                            "estimated_usd": recorded_cost_range({"model_usage": [usage]}),
                        }
                    )
                epics.put(c, e)
        c.execute(
            "UPDATE backlog_jobs SET status=%s,result=%s WHERE id=%s", (status, Jsonb(result), job["id"])
        )


def reconcile_request(job_id):
    with connection() as c:
        locked(c)
        row = c.execute("SELECT kind,status,payload FROM backlog_jobs WHERE id=%s", (job_id,)).fetchone()
        if not row or row[0] != "publish" or row[1] != "uncertain":
            raise Conflict("Only uncertain publication can be reconciled")
        from ..repositories.context import selected

        if selected() and row[2]["ticket"]["repository"] != selected():
            raise Conflict("Publication belongs to another repository")
        data = {**row[2], "reconcile_only": True}
        c.execute("UPDATE backlog_jobs SET status='pending',payload=%s WHERE id=%s", (Jsonb(data), job_id))
        return {"id": job_id, "status": "pending"}


def ai_idempotent(request_id, idea, repository, session_id=None, answer=""):
    content = fingerprint([idea, repository, session_id, answer])
    with connection() as c:
        locked(c)
        old = c.execute("SELECT digest,result FROM backlog_requests WHERE id=%s", (request_id,)).fetchone()
        if old:
            if old[0] != content:
                raise Conflict("Drafting request key reused with different input")
            return old[1]
        result = ai_request(idea, repository, session_id, answer, c)
        c.execute("INSERT INTO backlog_requests VALUES(%s,%s,%s)", (request_id, content, Jsonb(result)))
        return result

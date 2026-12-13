"""Single-owner portfolio projection and explicit, evidence-bound epic acceptance.

This workspace spans repositories; it never starts agents or grants execution approval.
Planning state remains in epics. Delivery decisions have their own revision and audit.
"""

import asyncio
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, HTTPException
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field

from .backlog.store import Conflict, locked
from .domain import digest
from .governance import attribution, record
from .prs.store import manual_delivery
from .storage import connection

router = APIRouter(prefix="/v1/product-owner")
TERMINAL = {
    "pr_opened",
    "pr_open_clean",
    "pr_behind_base",
    "pr_conflicted",
    "pr_merged",
    "merged",
    "pr_closed_unmerged",
    "needs_attention",
    "cancelled",
    "expired",
}


def migrate(c):
    c.execute("CREATE TABLE IF NOT EXISTS product_projects(id text PRIMARY KEY,payload jsonb NOT NULL)")
    c.execute("CREATE TABLE IF NOT EXISTS epic_delivery(id text PRIMARY KEY,payload jsonb NOT NULL)")
    c.execute("INSERT INTO schema_versions VALUES (18) ON CONFLICT DO NOTHING")


class Project(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=3, max_length=120, pattern=r"\S")
    outcome: str = Field(min_length=10, max_length=2000, pattern=r"\S")
    owner: str = Field(min_length=2, max_length=120, pattern=r"\S")
    epic_ids: list[str] = Field(default_factory=list, max_length=200)


class ProjectEdit(Project):
    expected_revision: int = Field(ge=1)


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["close", "cancel", "reopen"]
    expected_digest: str = Field(min_length=64, max_length=64)
    confirmed: bool = False
    summary: str = Field(min_length=10, max_length=2000, pattern=r"\S")
    accepted_criteria: list[int] = Field(default_factory=list, max_length=12)
    deferred: dict[str, str] = Field(default_factory=dict, max_length=100)


def ensure_open(c, epic_id):
    if epic_id:
        row = c.execute("SELECT payload FROM epic_delivery WHERE id=%s", (epic_id,)).fetchone()
        if row and row[0]["state"] in {"closed", "cancelled"}:
            raise Conflict("Reopen the epic in Product Owner before changing or starting its stories")


def project_save(data, key=None, revision=None):
    with connection() as c:
        locked(c)
        projects = {r[0]["id"]: r[0] for r in c.execute("SELECT payload FROM product_projects")}
        if key and (key not in projects or projects[key]["revision"] != revision):
            raise Conflict("Project changed; refresh before saving")
        ids = data["epic_ids"]
        if len(ids) != len(set(ids)):
            raise Conflict("An epic can appear only once in a project")
        known = {r[0] for r in c.execute("SELECT id FROM epics")}
        if not set(ids) <= known:
            raise Conflict("Select existing epics")
        if any(set(ids) & set(p["epic_ids"]) for k, p in projects.items() if k != key):
            raise Conflict("An epic already belongs to another project; remove that assignment first")
        key = key or str(uuid4())
        value = {**data, "id": key, "revision": (revision or 0) + 1, **attribution()}
        c.execute(
            "INSERT INTO product_projects VALUES(%s,%s) ON CONFLICT(id) DO UPDATE SET payload=excluded.payload",
            (key, Jsonb(value)),
        )
        record(c, "project:" + key, "edit" if revision else "create", value)
        return value


def story_view(t, runs, pending):
    attempts = [
        r
        for r in runs
        if r.get("repository") == t["repository"]
        and (
            r.get("backlog_item_id") == t["id"]
            or (not r.get("backlog_item_id") and r["id"] == t.get("run_id"))
        )
    ]
    current = next((r for r in attempts if r.get("approved_revision") == t["revision"]), None)
    active = any(r["state"] not in TERMINAL for r in attempts) or t["id"] in pending
    return {
        "id": t["id"],
        "title": t["draft"]["title"],
        "repository": t["repository"],
        "revision": t["revision"],
        "content_digest": t.get("content_digest"),
        "state": t["state"],
        "questions": t["draft"].get("questions", []),
        "acceptance_criteria": t["draft"].get("acceptance_criteria", []),
        "dependencies": t["draft"].get("blocked_by", []),
        "priority": t.get("priority", "medium"),
        "merged": bool(current and current["state"] == "pr_merged"),
        "active": active,
        "run": {
            k: current.get(k)
            for k in ("id", "state", "revision", "pr", "pr_lifecycle", "plan_digest", "events")
        }
        if current
        else None,
    }


def overview(c):
    epics = [r[0] for r in c.execute("SELECT payload FROM epics ORDER BY payload->>'updated_at' DESC,id")]
    tickets = [r[0] for r in c.execute("SELECT payload FROM backlog_items ORDER BY id")]
    deliveries = {r[0]: r[1] for r in c.execute("SELECT id,payload FROM epic_delivery")}
    runs = []
    for run, observation in c.execute(
        "SELECT s.payload,p.payload FROM run_snapshots s LEFT JOIN pr_observations p ON p.run_id=s.id ORDER BY s.updated_at DESC,s.id"
    ):
        if run.get("mode") != "live":
            continue
        r = manual_delivery(dict(run), observation)
        if observation and not observation.get("error") and r["state"] in {"pr_opened", "merged"}:
            r["state"] = observation["state"]
            r["pr_lifecycle"] = {
                k: v
                for k, v in observation.items()
                if k not in {"checked_at", "state_since", "last_observed_state", "blocker_history"}
            }
        runs.append(r)
    pending = {
        r[0]
        for r in c.execute(
            "SELECT i.ticket->>'backlog_item_id' FROM ticket_intakes i LEFT JOIN run_snapshots s ON s.id=i.id WHERE i.status IN ('queued','dispatching') OR (i.status='started' AND s.id IS NULL)"
        )
    }
    pending.update(
        r[0]
        for r in c.execute(
            "SELECT payload->>'item_id' FROM backlog_jobs WHERE status IN ('pending','running','uncertain') AND kind IN ('publish','handoff')"
        )
    )
    generation_pending = {
        r[0]
        for r in c.execute(
            "SELECT payload->>'epic_id' FROM backlog_jobs WHERE kind='epic_ai' AND status IN ('pending','running','uncertain')"
        )
    }
    views = []
    for e in epics:
        items = [t for t in tickets if t.get("epic_id") == e["id"] or t["id"] in e.get("items", [])]
        stories = [story_view(t, runs, pending) for t in items]
        stories.sort(key=lambda t: ({"high": 0, "medium": 1, "low": 2}[t["priority"]], t["title"], t["id"]))
        completed = sum(t["merged"] for t in stories)
        lifecycle = deliveries.get(e["id"], {"revision": 0, "state": "open", "history": []})
        missing_ids = sorted(set(e.get("items", [])) - {t["id"] for t in stories})
        blockers = [f"Missing materialized story: {item_id}" for item_id in missing_ids]
        blockers.extend(f"Ongoing or unconfirmed work: {t['title']}" for t in stories if t["active"])
        if e["id"] in generation_pending:
            blockers.append("Epic planning is pending or awaiting reconciliation.")
        if e["state"] != "materialized" or not stories:
            blockers.append("Create the approved stories before accepting delivery.")
        closure_available = lifecycle["state"] == "open" and not blockers
        state = (
            lifecycle["state"]
            if lifecycle["state"] != "open"
            else "ready_for_closure"
            if closure_available and completed == len(stories)
            else "in_progress"
            if e["state"] == "materialized"
            else e["state"]
        )
        value = {
            "id": e["id"],
            "repository": e["repository"],
            "title": e["goal"]["title"],
            "outcome": e["goal"]["outcome"],
            "success_criteria": e["goal"]["success_criteria"],
            "planning_state": e["state"],
            "epic_revision": e["revision"],
            "content_digest": e.get("content_digest"),
            "questions": e["proposal"].get("questions", []),
            "state": state,
            "stories": stories,
            "completed": completed,
            "total": len(stories),
            "delivery": lifecycle,
            "generation_pending": e["id"] in generation_pending,
            "closure_available": closure_available,
            "closure_blockers": blockers,
        }
        value["snapshot_digest"] = digest(value)
        views.append(value)
    projects = [r[0] for r in c.execute("SELECT payload FROM product_projects ORDER BY payload->>'title',id")]
    associated = {t["id"] for e in views for t in e["stories"]}
    standalone = [story_view(t, runs, pending) for t in tickets if t["id"] not in associated]
    decisions = []
    for e in [
        *views,
        {"id": "", "state": "open", "planning_state": "draft", "questions": [], "stories": standalone},
    ]:
        if e["state"] in {"closed", "cancelled", "archived"}:
            continue
        if e["questions"] or e["planning_state"] == "ready_for_approval" or e["state"] == "ready_for_closure":
            kind = (
                "clarify_epic"
                if e["questions"]
                else "close_epic"
                if e["state"] == "ready_for_closure"
                else "approve_epic"
            )
            decisions.append(
                {
                    "id": e["id"],
                    "epic_id": e["id"],
                    "kind": kind,
                    "title": e["title"],
                    "repository": e["repository"],
                    "target": "epic",
                }
            )
        for t in e["stories"]:
            run = t["run"]
            kind = (
                "review_run"
                if run
                and run["state"]
                in {
                    "awaiting_plan_approval",
                    "awaiting_review_retry",
                    "needs_attention",
                    "merge_unconfirmed",
                    "pr_conflicted",
                    "pr_behind_base",
                    "pr_opened",
                    "pr_open_clean",
                }
                else "clarify_ticket"
                if t["questions"]
                else "approve_ticket"
                if t["state"] == "ready_for_approval"
                else None
            )
            if kind and not t["merged"]:
                decisions.append(
                    {
                        "id": run["id"] if kind == "review_run" else t["id"],
                        "epic_id": e["id"],
                        "kind": kind,
                        "title": t["title"],
                        "repository": t["repository"],
                        "target": "run" if kind == "review_run" else "ticket",
                    }
                )
    assigned = {k for p in projects for k in p["epic_ids"]}
    return {
        "projects": projects,
        "epics": views,
        "unassigned_epic_ids": [e["id"] for e in views if e["id"] not in assigned],
        "decisions": decisions,
        "standalone_stories": standalone,
    }


def read():
    with connection() as c:
        c.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        return overview(c)


def decide(key, body):
    with connection() as c:
        locked(c)
        view = next((e for e in overview(c)["epics"] if e["id"] == key), None)
        if not view or view["snapshot_digest"] != body.expected_digest:
            raise Conflict("Epic or delivery evidence changed; refresh and review again")
        if not body.confirmed:
            raise Conflict("Explicit Product Owner confirmation required")
        old = view["delivery"]
        if body.action == "reopen":
            if old["state"] not in {"closed", "cancelled"}:
                raise Conflict("Only a closed or cancelled epic can be reopened")
            state = "open"
        else:
            if old["state"] != "open":
                raise Conflict("Reopen this epic before making another delivery decision")
            if view["generation_pending"] or any(t["active"] for t in view["stories"]):
                raise Conflict(
                    "Ongoing or unconfirmed work must finish or be resolved before closure or cancellation"
                )
            if body.action == "close":
                if not view["closure_available"]:
                    raise Conflict("Create the approved stories before accepting delivery")
                if sorted(body.accepted_criteria) != list(range(len(view["success_criteria"]))):
                    raise Conflict(
                        "Confirm every epic success criterion; merged code alone is not business acceptance"
                    )
                unfinished = {t["id"] for t in view["stories"] if not t["merged"]}
                if set(body.deferred) != unfinished or any(
                    len(v.strip()) < 10 or len(v) > 1000 for v in body.deferred.values()
                ):
                    raise Conflict(
                        "Every unfinished story needs an explicit deferral reason of 10–1000 characters"
                    )
                state = "closed"
            else:
                state = "cancelled"
        event = {
            "action": body.action,
            "summary": body.summary.strip(),
            "accepted_criteria": body.accepted_criteria,
            "deferred": body.deferred,
            "snapshot_digest": view["snapshot_digest"],
            "epic_revision": view["epic_revision"],
            "stories": [{k: t[k] for k in ("id", "revision", "merged")} for t in view["stories"]],
            **attribution(),
        }
        value = {"state": state, "revision": old["revision"] + 1, "history": [*old["history"], event]}
        c.execute(
            "INSERT INTO epic_delivery VALUES(%s,%s) ON CONFLICT(id) DO UPDATE SET payload=excluded.payload",
            (key, Jsonb(value)),
        )
        record(c, "epic:" + key, body.action, event)
        return value


async def safe(fn, *args):
    try:
        return await asyncio.to_thread(fn, *args)
    except Conflict as exc:
        raise HTTPException(409, str(exc)) from None


@router.get("")
async def listing():
    return await safe(read)


@router.post("/projects", status_code=201)
async def create_project(body: Project):
    return await safe(project_save, body.model_dump())


@router.post("/projects/{key}")
async def edit_project(key: str, body: ProjectEdit):
    return await safe(
        project_save, body.model_dump(exclude={"expected_revision"}), key, body.expected_revision
    )


@router.post("/epics/{key}/decision")
async def epic_decision(key: str, body: Decision):
    return await safe(decide, key, body)

"""Deterministic dependency enforcement shared by direct and external intake."""

from ..storage import connection
from .store import Conflict, approved

# Only a verified manual delivery can override a stopped workflow.
_OBSERVATION_APPLIES = """(s.payload->>'state' IN ('pr_opened','merged') OR
    (p.payload ? 'manual_pr' AND p.payload->>'state'='pr_merged'
     AND p.payload->>'repository'=s.payload->>'repository'
     AND p.payload->>'ticket'=s.payload->>'backlog_item_id'
     AND p.payload->>'approved_revision'=s.payload->>'approved_revision'))"""


def validate(c, item):
    rows = c.execute(
        "SELECT payload FROM backlog_items WHERE payload->>'repository'=%s", (item["repository"],)
    )
    items = {r[0]["id"]: r[0] for r in rows}
    items[item["id"]] = item
    visiting, done = set(), set()

    def visit(key):
        if key in visiting:
            raise Conflict("Circular or self dependency is not allowed")
        if key in done:
            return
        target = items[key]
        visiting.add(key)
        for edge in target["draft"].get("blocked_by", []):
            if edge["item_id"] not in items:
                raise Conflict("Dependency belongs to another repository or does not exist")
            if edge["revision"] != items[edge["item_id"]]["revision"]:
                raise Conflict("Dependency revision changed; select the current revision")
            visit(edge["item_id"])
        visiting.remove(key)
        done.add(key)

    visit(item["id"])


def blockers(c, item):
    result = []
    for edge in item["draft"].get("blocked_by", []):
        row = c.execute("SELECT payload FROM backlog_items WHERE id=%s", (edge["item_id"],)).fetchone()
        target = row[0] if row else None
        name = (
            target["draft"]["title"]
            if target and target["repository"] == item["repository"]
            else edge["item_id"]
        )
        if not target or target["repository"] != item["repository"] or target["revision"] != edge["revision"]:
            result.append(f"{name}: dependency revision changed or unavailable")
            continue
        if target["state"] in {"archived", "rejected"}:
            result.append(f"{name}: dependency is {target['state']}")
            continue
        merged = c.execute(
            f"""SELECT 1 FROM run_snapshots s LEFT JOIN pr_observations p ON p.run_id=s.id
            WHERE s.payload->>'backlog_item_id'=%s AND s.payload->>'approved_revision'=%s
            AND (s.payload->>'state'='pr_merged' OR
                 ({_OBSERVATION_APPLIES} AND p.payload->>'state'='pr_merged'
                  AND p.payload->>'error' IS NULL))
            AND s.payload->>'mode'='live' LIMIT 1""",
            (edge["item_id"], str(edge["revision"])),
        ).fetchone()
        if not merged:
            result.append(f"{name} v{edge['revision']}: awaiting confirmed merge")
    return result


def require(c, item):
    from ..product_owner import ensure_open

    ensure_open(c, item.get("epic_id"))
    reasons = blockers(c, item)
    if reasons:
        raise Conflict("Blocked by dependencies: " + "; ".join(reasons))


def gate_ticket(t, c=None):
    if c is None:
        with connection() as db:
            return gate_ticket(t, db)
    if t.provider == "backlog":
        row = c.execute("SELECT payload FROM backlog_items WHERE id=%s", (t.backlog_item_id,)).fetchone()
    elif t.provider == "github":
        link = c.execute(
            "SELECT item_id,revision FROM backlog_issue_links WHERE repository=%s AND issue_number=%s",
            (t.repository, str(t.external_id)),
        ).fetchone()
        row = (
            c.execute("SELECT payload FROM backlog_items WHERE id=%s", (link[0],)).fetchone()
            if link
            else None
        )
        if link and (not row or row[0]["revision"] != link[1]):
            raise Conflict("Published backlog revision changed; publish and approve the current revision")
    else:
        row = None
    if row:
        item = row[0]
        approved(item, t.approved_revision if t.provider == "backlog" else item["revision"])
        require(c, item)
        if t.provider == "github":
            from .models import as_ticket

            expected = as_ticket(item)
            marker = f"<!-- sdlc-backlog:{item['id']}:{item['revision']} -->"
            if t.title != expected.title or t.body != expected.body + "\n\n" + marker:
                raise Conflict("Published issue content changed; review and approve a new backlog revision")
            t = t.model_copy(
                update={
                    "backlog_item_id": item["id"],
                    "approved_revision": item["revision"],
                    "epic_scope": expected.epic_scope,
                }
            )
    elif t.provider == "backlog":
        raise Conflict("Backlog ticket not found")
    return t


def queue(repository):
    from .models import check

    with connection() as c:
        items = [
            r[0]
            for r in c.execute(
                "SELECT payload FROM backlog_items WHERE payload->>'repository'=%s", (repository,)
            )
        ]
        closed_epics = {
            r[0]: r[1]["state"]
            for r in c.execute("SELECT id,payload FROM epic_delivery")
            if r[1]["state"] in {"closed", "cancelled"}
        }
        entries = []
        for i in items:
            if i["state"] in {"archived", "rejected"}:
                continue
            reasons = blockers(c, i)
            state = "blocked" if reasons else "awaiting_ticket_approval"
            if i["state"] in {"sent_to_sdlc", "published"}:
                state = i["state"]
            elif i["state"] == "approved" and not reasons:
                state = "ready_to_start"
            run = c.execute(
                f"""SELECT COALESCE(CASE WHEN {_OBSERVATION_APPLIES}
                    AND p.payload->>'error' IS NULL THEN p.payload->>'state' END,s.payload->>'state'), s.id
                FROM run_snapshots s LEFT JOIN pr_observations p ON p.run_id=s.id
                WHERE s.payload->>'backlog_item_id'=%s AND s.payload->>'approved_revision'=%s
                AND s.payload->>'mode'='live'
                ORDER BY s.updated_at DESC LIMIT 1""",
                (i["id"], str(i["revision"])),
            ).fetchone()
            if run:
                state = "merged" if run[0] == "pr_merged" else "run_" + run[0]
            readiness = check(i)
            if state == "ready_to_start" and not readiness["ready"]:
                state = "blocked"
                reasons.extend(readiness["reasons"])
            if state == "merged":
                group = "completed"
            elif state.startswith("run_"):
                if any(word in state for word in ("stopped", "failed", "attention", "cancel", "closed")):
                    group = "blocked"
                    reasons.append("Run needs attention; inspect its recorded outcome before retrying")
                else:
                    group = "in_progress"
            elif state == "ready_to_start":
                group = "ready"
            elif reasons:
                group = "blocked"
            elif state in {"published", "sent_to_sdlc"}:
                group = "in_progress"
            else:
                group = "approval"
            if i.get("epic_id") in closed_epics and group != "completed":
                group = "blocked"
                reasons.append("Epic is " + closed_epics[i["epic_id"]] + "; reopen it in Product Owner first")
            entries.append(
                {
                    "id": i["id"],
                    "title": i["draft"]["title"],
                    "revision": i["revision"],
                    "epic_id": i.get("epic_id"),
                    "priority": i.get("priority", "medium"),
                    "sequence": i.get("sequence", 100),
                    "status": state,
                    "group": group,
                    "run_id": run[1] if run else i.get("run_id"),
                    "can_start": group == "ready",
                    "readiness": readiness,
                    "blockers": reasons,
                    "schedule_revision": i.get("schedule_revision", 0),
                }
            )
    ranks = {"ready": 0, "in_progress": 1, "approval": 2, "blocked": 3, "completed": 4}
    entries.sort(
        key=lambda i: (
            ranks[i["group"]],
            {"high": 0, "medium": 1, "low": 2}[i["priority"]],
            i["sequence"],
            i["id"],
        )
    )
    next_ready = next((i["id"] for i in entries if i["can_start"]), None)
    next_review = next((i["id"] for i in entries if i["group"] == "approval"), None)
    return [
        {**i, "next_up": i["id"] == next_ready, "next_in_sequence": i["id"] == next_review} for i in entries
    ]


def with_delivery(items):
    """One operational projection per repository, shared by all ticket surfaces."""
    projections = {r: {i["id"]: i for i in queue(r)} for r in {i["repository"] for i in items}}
    positions = {r: {key: n for n, key in enumerate(rows)} for r, rows in projections.items()}
    ordered = sorted(
        items, key=lambda i: (i["repository"], positions[i["repository"]].get(i["id"], 1000000), i["id"])
    )
    return [{**i, "delivery": projections[i["repository"]].get(i["id"])} for i in ordered]

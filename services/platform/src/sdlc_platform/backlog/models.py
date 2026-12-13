from pydantic import BaseModel, ConfigDict, Field

from ..tickets.models import readiness, ticket


class TicketDependency(BaseModel):
    model_config = ConfigDict(extra="forbid")
    item_id: str = Field(min_length=1, max_length=100)
    revision: int = Field(ge=1)
    reason: str = Field(min_length=5, max_length=500)


class Draft(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(default="", max_length=120)
    requirement: str = Field(default="", max_length=2500)
    acceptance_criteria: list[str] = Field(default_factory=list, max_length=12)
    out_of_scope: str = Field(default="", max_length=1000)
    dependencies: str = Field(default="", max_length=1000)
    constraints: str = Field(default="", max_length=1000)
    blocked_by: list[TicketDependency] = Field(default_factory=list, max_length=20)
    questions: list[str] = Field(default_factory=list, max_length=10)


def body(d):
    return "\n\n".join(
        [
            "## Requirement\n" + d["requirement"],
            "## Acceptance Criteria\n" + "\n".join("- " + c for c in d["acceptance_criteria"]),
            "## Out of Scope\n" + (d["out_of_scope"] or "None specified"),
            "## Dependencies\n"
            + (
                (d["dependencies"] or "None specified")
                + "".join(
                    f"\n- {x['item_id']} v{x['revision']}: {x['reason']}" for x in d.get("blocked_by", [])
                )
            ),
            "## Constraints\n" + (d["constraints"] or "None specified"),
        ]
    )


def as_ticket(item):
    t = ticket(
        "backlog",
        f"{item['id']}:{item['revision']}",
        "BL-" + item["id"][:8],
        item["draft"]["title"],
        body(item["draft"]),
        [],
        "",
        item["updated_at"],
        item["repository"],
    )
    updates = {"backlog_item_id": item["id"], "approved_revision": item["revision"]}
    if item.get("epic_risks"):
        updates["epic_risks"] = item["epic_risks"]
    if item.get("epic_scope"):
        updates["epic_scope"] = item["epic_scope"]
    return t.model_copy(update=updates)


def check(item):
    r = readiness(as_ticket(item))
    if item["draft"]["questions"]:
        r = {
            "ready": False,
            "status": "Needs Clarification",
            "reasons": [*r["reasons"], "Resolve all business questions before approval"],
        }
    return r


class AIResult(BaseModel):
    model_config = ConfigDict(extra="forbid")
    drafts: list[Draft] = Field(min_length=1, max_length=5)

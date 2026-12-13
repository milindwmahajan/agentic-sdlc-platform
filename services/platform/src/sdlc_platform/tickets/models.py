import hashlib
import json
import re
from typing import Literal, Protocol

from pydantic import BaseModel, Field

TEMPLATE = """## Requirement
Describe the user need and expected behavior.

## Acceptance Criteria
- Given a valid request, the expected result is returned.
- Invalid input returns the specified error without changing data.
- Existing behavior and regression tests continue to pass.

## Out of Scope
List excluded changes.

## Constraints
List compatibility, security or performance requirements, if applicable.
"""


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def sections(body):
    result, current = {}, None
    for line in body.splitlines():
        heading = re.match(r"^\s{0,3}#{1,6}\s+(.+?)\s*#*\s*$", line)
        if heading:
            current = heading[1].strip().lower().rstrip(":")
            result.setdefault(current, [])
        elif current:
            result[current].append(line)
    return {k: "\n".join(v).strip() for k, v in result.items()}


def criteria_from(body):
    ac = sections(body).get("acceptance criteria", "")
    return [
        m[1].strip()
        for line in ac.splitlines()
        if (m := re.match(r"^\s*(?:[-*+] |\d+[.)] )(?:\[[ xX]\]\s*)?(.+)$", line))
    ]


class ExternalTicket(BaseModel):
    provider: Literal["github", "linear", "jira", "backlog"]
    external_id: str = Field(min_length=1, max_length=150)
    key: str = Field(min_length=1, max_length=150)
    title: str = Field(max_length=1000)
    body: str = Field(max_length=16000)
    acceptance_criteria: list[str]
    labels: list[str]
    url: str = Field(max_length=1000)
    content_digest: str
    updated_at: str
    repository: str
    epic_risks: list[dict] = Field(default_factory=list)
    epic_scope: dict | None = None
    open: bool = True
    backlog_item_id: str | None = None
    approved_revision: int | None = None


def ticket(provider, external_id, key, title, body, labels, url, updated_at, repository, opened=True):
    content = {"title": title or "", "body": body or ""}
    return ExternalTicket(
        provider=provider,
        external_id=str(external_id),
        key=str(key),
        **content,
        labels=sorted(set(labels)),
        url=url,
        updated_at=updated_at,
        repository=repository,
        open=opened,
        acceptance_criteria=criteria_from(content["body"]),
        content_digest=fingerprint(content),
    )


def readiness(t: ExternalTicket):
    reasons = []
    if not 3 <= len(t.title.strip()) <= 120:
        reasons.append("Title must contain 3–120 characters")
    parts = sections(t.body)
    summary = parts.get("requirement", parts.get("requirement summary", ""))
    if len(summary) < 10:
        reasons.append("Add a ## Requirement section describing the expected behavior")
    if not t.acceptance_criteria:
        reasons.append("Add an explicit list under ## Acceptance Criteria")
    if len(t.acceptance_criteria) > 12 or any(not 5 <= len(c) <= 500 for c in t.acceptance_criteria):
        reasons.append("Use 1–12 acceptance criteria, each 5–500 characters")
    if len(t.body) > 4000:
        reasons.append("Keep the ticket body within 4,000 characters for this execution profile")
    placeholders = {"tbd", "todo", "...", "<describe>", "[describe]"}
    if summary.lower() in placeholders or any(c.lower() in placeholders for c in t.acceptance_criteria):
        reasons.append("Replace placeholder requirements and acceptance criteria")
    if t.body.strip() == TEMPLATE.strip():
        reasons.append("Replace the example template with task-specific requirements")
    if not t.open:
        reasons.append("Ticket must be open")
    return {
        "ready": not reasons,
        "status": "Ready" if not reasons else "Needs Acceptance Criteria",
        "reasons": reasons,
    }


class TicketProvider(Protocol):
    def normalize(self, payload: dict, repository: str) -> ExternalTicket | None: ...


class WritableTicketProvider(TicketProvider, Protocol):
    def publish_approved(
        self, ticket: dict, marker: str, labels: list[str], reconcile_only: bool = False
    ) -> dict: ...

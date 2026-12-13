"""Bounded product planning contracts. Model output never authorizes execution."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Nonblank = Annotated[str, Field(min_length=1, max_length=1000, pattern=r"\S")]

from ..backlog.models import Draft


class Goal(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=3, max_length=120)
    outcome: str = Field(min_length=10, max_length=4000)
    success_criteria: list[Nonblank] = Field(min_length=1, max_length=12)
    out_of_scope: str = Field(default="", max_length=2000)
    constraints: str = Field(default="", max_length=2000)


class Dependency(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str = Field(min_length=1, max_length=40)
    reason: str = Field(min_length=5, max_length=500)


class ProposedTicket(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str = Field(pattern=r"^[A-Za-z0-9_-]{1,40}$")
    draft: Draft
    blocked_by: list[Dependency] = Field(default_factory=list, max_length=10)
    priority: Literal["high", "medium", "low"] = "medium"
    sequence: int = Field(default=100, ge=0, le=10000)
    duplicate_notes: str = Field(default="", max_length=1000)
    size: Literal["S", "M", "L"] | None = None
    likely_files: list[str] = Field(default_factory=list, max_length=12)


class Risk(BaseModel):
    model_config = ConfigDict(extra="forbid")
    failure: str = Field(min_length=5, max_length=500)
    mitigation: str = Field(min_length=5, max_length=1000)
    verification: str = Field(min_length=5, max_length=1000)
    owner: str = Field(min_length=2, max_length=120)
    severity: Literal["high", "medium", "low"] = "medium"
    affects: list[str] = Field(default_factory=list, max_length=10)


class Proposal(BaseModel):
    model_config = ConfigDict(extra="forbid")
    questions: list[str] = Field(default_factory=list, max_length=10)
    tickets: list[ProposedTicket] = Field(default_factory=list, max_length=10)
    risks: list[Risk] = Field(default_factory=list, max_length=12)
    rationale: str = Field(default="", max_length=2000)

    def related_scope(self, key: str) -> list[dict]:
        """Bound context to the approved proposal, including independent sibling routes."""
        return [
            {
                "key": other.key,
                "title": other.draft.title,
                "requirement_excerpt": other.draft.requirement[:300],
                "depends_on": [edge.key for edge in other.blocked_by],
            }
            for other in self.tickets
            if other.key != key
        ]

    @model_validator(mode="after")
    def graph(self):
        graph = {t.key: [d.key for d in t.blocked_by] for t in self.tickets}
        if len(graph) != len(self.tickets):
            raise ValueError("Ticket keys must be unique")
        visiting, done = set(), set()

        def visit(key):
            if key not in graph:
                raise ValueError("Dependency must reference a proposed ticket key")
            if key in visiting:
                raise ValueError("Circular or self dependency is not allowed")
            if key in done:
                return
            visiting.add(key)
            for other in graph[key]:
                visit(other)
            visiting.remove(key)
            done.add(key)

        for key in graph:
            visit(key)
        if any(t.draft.blocked_by for t in self.tickets):
            raise ValueError("Use proposal dependency keys; do not invent backlog IDs")
        return self

import asyncio
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field

from ..backlog import store as backlog
from ..backlog.dependencies import queue
from ..backlog.routes import repository, safe
from ..repositories.context import plan_approval_mode, require_ready
from . import store
from .models import Goal, Proposal

router = APIRouter(prefix="/v1/epics")


class Command(BaseModel):
    expected_revision: int = Field(ge=1)
    action: Literal["edit", "ready", "approve", "archive", "materialize"]
    goal: Goal | None = None
    proposal: Proposal | None = None
    confirmed: bool = False


class Generate(BaseModel):
    expected_revision: int = Field(ge=1)
    request_id: UUID
    answer: str = Field(default="", max_length=4000)
    paid_acknowledged: bool = False


@router.get("")
async def listing():
    return {
        "epics": await safe(store.listing, repository()),
        "queue": await safe(queue, repository()),
        "delivery_costs": await safe(store.delivery_costs, repository()),
        "plan_approval_mode": plan_approval_mode(),
    }


@router.post("", status_code=201)
async def create(goal: Goal, idempotency_key: Annotated[UUID | None, Header()] = None):
    return await safe(store.create, goal.model_dump(), repository(), idempotency_key)


@router.post("/{key}/commands")
async def command(key: str, body: Command):
    if body.action == "materialize":
        return await safe(store.materialize, key, body.expected_revision)
    if body.action == "edit" and (body.goal is None or body.proposal is None):
        raise HTTPException(422, "Goal and proposal required")
    return await safe(
        store.change,
        key,
        body.expected_revision,
        body.action,
        body.goal.model_dump() if body.goal else None,
        body.proposal.model_dump() if body.proposal else None,
        body.confirmed,
    )


@router.post("/{key}/generate", status_code=202)
async def generate(key: str, body: Generate):
    try:
        await asyncio.to_thread(require_ready)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from None
    return await safe(
        store.generate, key, body.expected_revision, str(body.request_id), body.answer, body.paid_acknowledged
    )


class Schedule(BaseModel):
    expected_revision: int = Field(ge=0)
    priority: Literal["high", "medium", "low"]
    sequence: int = Field(ge=0, le=10000)


def schedule(key, body):
    from ..governance import record
    from ..storage import connection

    with connection() as c:
        backlog.locked(c)
        i = backlog.get(key, c)
        if i.get("schedule_revision", 0) != body.expected_revision:
            raise backlog.Conflict("Queue order changed; refresh")
        i.update(priority=body.priority, sequence=body.sequence, schedule_revision=body.expected_revision + 1)
        result = backlog.write(c, i)
        record(c, "backlog:" + key, "schedule", body.model_dump())
        return result


@router.post("/queue/{key}")
async def scheduling(key: str, body: Schedule):
    return await safe(schedule, key, body)

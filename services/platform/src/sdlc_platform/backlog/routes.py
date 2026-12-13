import asyncio
import os
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from . import store
from .models import Draft

router = APIRouter(prefix="/v1/backlog")


class Edit(BaseModel):
    expected_revision: int = Field(ge=1)
    action: Literal["edit", "ready", "approve", "archive", "reject"]
    draft: Draft | None = None


class Handoff(BaseModel):
    approved_revision: int = Field(ge=1)
    mark_ready: bool = False
    expected_plan_approval_mode: Literal["manual", "auto_when_clear"] | None = None


class AIRequest(BaseModel):
    request_id: UUID
    idea: str = Field(min_length=10, max_length=4000)
    session_id: str | None = None
    answer: str = Field(default="", max_length=4000)


def repository():
    from ..repositories.context import selected

    return selected() or os.environ.get("TICKET_REPOSITORY", "example/task-tracker-pilot")


async def safe(fn, *args):
    try:
        from ..repositories.context import require_ready

        if fn in (store.ai_idempotent, store.handoff, store.publish):
            await asyncio.to_thread(require_ready)
        return await asyncio.to_thread(fn, *args)
    except (store.Conflict, ValueError) as e:
        raise HTTPException(409, str(e)) from None


@router.get("")
async def listing(
    q: Annotated[str, Query(max_length=200)] = "",
    cursor: Annotated[str | None, Query(max_length=2000)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 200,
):
    from ..repositories.context import plan_approval_mode

    value = await safe(store.listing, q, cursor, limit)
    latest = next((j["status"] for j in value["jobs"] if j["kind"] == "publish"), None)
    capability = {"forbidden": "issues_write_required", "completed": "write_observed"}.get(
        latest, "not_verified"
    )
    return {
        **value,
        "plan_approval_mode": plan_approval_mode(),
        "publish_capability": {
            "status": capability,
            "message": "GitHub Issues: write is required to publish. Direct SDLC handoff needs no issue-write permission. Read-only API calls cannot conclusively verify fine-grained write access.",
        },
    }


@router.post("", status_code=201)
async def create(draft: Draft):
    return await safe(store.create, draft.model_dump(), repository())


@router.post("/ai", status_code=202)
async def ai(body: AIRequest):
    return await safe(
        store.ai_idempotent, str(body.request_id), body.idea, repository(), body.session_id, body.answer
    )


@router.post("/{item_id}/commands")
async def change(item_id: str, body: Edit):
    if body.action == "edit" and body.draft is None:
        raise HTTPException(422, "Draft fields required")
    return await safe(
        store.change,
        item_id,
        body.expected_revision,
        body.action,
        body.draft.model_dump() if body.draft else None,
    )


@router.post("/{item_id}/publish", status_code=202)
async def publish(item_id: str, body: Handoff):
    return await safe(store.publish, item_id, body.approved_revision, body.mark_ready)


@router.post("/{item_id}/handoff", status_code=202)
async def handoff(item_id: str, body: Handoff):
    return await safe(store.handoff, item_id, body.approved_revision, body.expected_plan_approval_mode)


@router.post("/jobs/{job_id}/reconcile", status_code=202)
async def reconcile(job_id: str):
    return await safe(store.reconcile_request, job_id)


@router.get("/{item_id}")
async def get_item(item_id: str):
    from .dependencies import with_delivery
    from .models import check

    item = await safe(store.get, item_id)
    return (await safe(with_delivery, [{**item, "readiness": check(item)}]))[0]

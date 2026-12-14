import asyncio
import os

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from ..live.policy import GateError
from ..stacks import public_catalog
from ..storage import runner_health
from ..tickets.routes import broker
from . import store
from .models import RepositoryInput

router = APIRouter(prefix="/v1/repositories")


class Edit(RepositoryInput):
    expected_revision: int = Field(ge=1)


class DoctorRequest(BaseModel):
    slug: str
    expected_revision: int = Field(ge=1)
    baseline: bool = True


class PreflightRequest(DoctorRequest):
    use_configured_runtime: bool = False


async def safe(fn, *args):
    try:
        return await asyncio.to_thread(fn, *args)
    except GateError as exc:
        raise HTTPException(409, str(exc)) from None


@router.get("")
async def listing():
    return await asyncio.to_thread(store.listing)


@router.get("/stacks")
async def stacks():
    def _load():
        runtimes = {}
        if os.environ.get("DATABASE_URL"):
            runtimes = runner_health().get("stack_runtimes") or {}
        return public_catalog(runtimes)

    return await asyncio.to_thread(_load)


@router.post("", status_code=201)
async def create(body: RepositoryInput):
    return await safe(store.save, body.model_dump())


@router.put("")
async def edit(body: Edit):
    return await safe(store.save, body.model_dump(exclude={"expected_revision"}), body.expected_revision)


@router.post("/disable")
async def disable(body: DoctorRequest):
    return await safe(store.disable, body.slug, body.expected_revision)


@router.post("/discover")
async def discover(body: DoctorRequest, request: Request):
    return await broker(
        request,
        {
            "action": "repository_doctor",
            "slug": body.slug,
            "revision": body.expected_revision,
            "discover_only": True,
        },
    )


@router.post("/preflight")
async def doctor(body: PreflightRequest, request: Request):
    return await broker(
        request,
        {
            "action": "repository_doctor",
            "slug": body.slug,
            "revision": body.expected_revision,
            "baseline": body.baseline,
            **({"use_configured_runtime": True} if body.use_configured_runtime else {}),
        },
    )

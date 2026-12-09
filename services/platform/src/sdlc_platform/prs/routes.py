from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field

from ..tickets.routes import broker

router = APIRouter()


class RecoveryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_head: str = Field(pattern=r"^[a-f0-9]{40}$")
    expected_base: str = Field(pattern=r"^[a-f0-9]{40}$")
    confirmed: bool


class RetryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_revision: int = Field(ge=0)
    confirmed: bool


@router.post("/v1/runs/{run_id}/pr/refresh")
async def refresh(run_id: str, request: Request):
    return await broker(request, {"action": "pr_refresh", "run_id": run_id})


@router.post("/v1/runs/{run_id}/pr/recover", status_code=202)
async def recover(run_id: str, body: RecoveryRequest, request: Request):
    from fastapi import HTTPException

    if not body.confirmed:
        raise HTTPException(422, "Explicit confirmation required before paid planning")
    return await broker(
        request, {"action": "pr_recover", "run_id": run_id, **body.model_dump(exclude={"confirmed"})}
    )


@router.post("/v1/runs/{run_id}/retry", status_code=202)
async def retry(run_id: str, body: RetryRequest, request: Request):
    from fastapi import HTTPException

    if not body.confirmed:
        raise HTTPException(422, "Explicit confirmation required before paid planning")
    return await broker(
        request, {"action": "run_retry", "run_id": run_id, "expected_revision": body.expected_revision}
    )

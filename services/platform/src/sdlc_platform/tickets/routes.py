import asyncio
import hashlib
import json
import os
from datetime import datetime
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from temporalio.exceptions import WorkflowAlreadyStartedError

from ..storage import runner_health
from . import store
from .models import TEMPLATE, fingerprint
from .providers import PROVIDERS
from .signatures import SignatureError, validate_linear_timestamp, verify

router = APIRouter()


class IntakeConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_revision: int = Field(ge=0)
    mode: Literal["manual_only", "auto_plan_on_ready_label"]
    trigger_label: str = Field(default="ready-for-ai", min_length=1, max_length=80, pattern=r"^\S(?:.*\S)?$")
    poll_interval: int = Field(default=60, ge=30, le=3600)


class StartTicket(BaseModel):
    model_config = ConfigDict(extra="forbid")
    number: int = Field(ge=1, le=1000000)
    content_digest: str = Field(pattern=r"^[a-f0-9]{64}$")


@router.get("/v1/tickets/config")
async def get_config():
    return {
        **await asyncio.to_thread(store.config),
        "watcher": await asyncio.to_thread(store.watcher),
        "template": TEMPLATE,
        "webhook_route": {
            "repository": os.getenv("TICKET_REPOSITORY", ""),
            "jira_project": os.getenv("TICKET_JIRA_PROJECT_KEY", ""),
            "jira_url_configured": os.getenv("TICKET_JIRA_BASE_URL", "").startswith("https://"),
            "linear_team": os.getenv("TICKET_LINEAR_TEAM_ID", ""),
        },
        "webhooks_configured": {
            p: bool(os.environ.get(f"TICKET_{p.upper()}_WEBHOOK_SECRET")) for p in PROVIDERS
        },
    }


@router.post("/v1/tickets/config")
async def update_config(body: IntakeConfig):
    result = await asyncio.to_thread(
        store.save_config, body.model_dump(exclude={"expected_revision"}), body.expected_revision
    )
    if result is None:
        raise HTTPException(409, "Intake configuration changed; reload before saving")
    return result


async def broker(request, args):
    from ..auth import actor

    args = {**args, "_actor": actor.get()}
    from ..repositories.context import current, require_ready

    if args["action"] != "repository_doctor" and current.get():
        if args["action"] in ("start", "import_start", "pr_recover", "run_retry"):
            await asyncio.to_thread(require_ready)
        args = {**args, "_repository_profile": current.get()}
    if args["action"] != "repository_doctor" and not (await asyncio.to_thread(runner_health)).get("ready"):
        raise HTTPException(503, "Live runner unavailable; no ticket work started")
    try:
        operation_id = (
            "repo-doctor-" + fingerprint(args)
            if args["action"] == "repository_doctor"
            else "ticket-operation-" + str(uuid4())
        )
        try:
            result = await request.app.state.temporal.execute_workflow(
                "TicketOperationWorkflow", args, id=operation_id, task_queue="sdlc-live"
            )
        except WorkflowAlreadyStartedError:
            result = await request.app.state.temporal.get_workflow_handle(operation_id).result()
    except Exception:  # noqa: BLE001 -- redact integration details
        raise HTTPException(503, "Ticket provider unavailable; no model calls were made") from None
    if result.get("error"):
        raise HTTPException(422, result["error"])
    return result


@router.get("/v1/tickets/github/issues")
async def browse(request: Request):
    return await broker(request, {"action": "browse"})


@router.post("/v1/tickets/github/start", status_code=202)
async def start(body: StartTicket, request: Request):
    return await broker(request, {"action": "start", **body.model_dump()})


@router.get("/v1/tickets/deliveries")
async def deliveries():
    from ..repositories.context import selected

    return await asyncio.to_thread(store.recent_deliveries, selected() or os.getenv("TICKET_REPOSITORY", ""))


@router.get("/v1/tickets/intakes")
async def intakes():
    return await asyncio.to_thread(store.list_intakes)


@router.post("/v1/webhooks/{provider}", status_code=202)
@router.post("/api/webhooks/{provider}", status_code=202)
async def webhook(provider: str, request: Request):
    if provider not in PROVIDERS:
        raise HTTPException(404, "Unknown provider")
    raw = bytearray()
    async for chunk in request.stream():
        raw.extend(chunk)
        if len(raw) > 262144:
            raise HTTPException(413, "Webhook exceeds 256 KiB")
    raw = bytes(raw)
    try:
        verify(provider, raw, request.headers)
    except SignatureError as exc:
        raise HTTPException(403, str(exc)) from None
    try:
        payload = json.loads(raw)
        if not isinstance(payload, dict):
            raise TypeError("Expected object")
        if provider == "linear":
            validate_linear_timestamp(payload)
        event = {
            "github": request.headers.get("x-github-event"),
            "linear": payload.get("type"),
            "jira": payload.get("webhookEvent"),
        }[provider]
        delivery = request.headers.get(
            {
                "github": "x-github-delivery",
                "linear": "linear-delivery",
                "jira": "x-atlassian-webhook-identifier",
            }[provider]
        )
        if provider == "jira" and not delivery:
            delivery = fingerprint(payload)  # Signed body identity for Jira senders without retry ID.
        if not delivery or len(delivery) > 200 or not event or len(event) > 100:
            raise ValueError("Missing or invalid event/delivery identity")
        repository = os.environ.get("TICKET_REPOSITORY", "")
        if provider == "github" and os.environ.get("SDLC_REPOSITORY_REGISTRY") == "1":
            from ..repositories.store import get as get_repository

            proposed = payload.get("repository", {}).get("full_name", "").lower()
            try:
                await asyncio.to_thread(get_repository, proposed)
                repository = proposed
            except ValueError:
                raise HTTPException(403, "Webhook repository is not onboarded") from None
        if not repository:
            raise HTTPException(403, "Webhook repository routing is not configured")
        eligible = (
            (provider == "github" and event == "issues")
            or (provider == "linear" and event == "Issue")
            or (
                provider == "jira"
                and event in {"jira:issue_created", "jira:issue_updated", "jira:issue_deleted"}
            )
        )
        t = PROVIDERS[provider].normalize(payload, repository) if eligible else None
        if t:
            ts = datetime.fromisoformat(t.updated_at)
            if ts.tzinfo is None:
                raise ValueError("Ticket timestamp requires timezone")
        if os.environ.get("SDLC_REPOSITORY_REGISTRY") == "1":
            from ..repositories.context import scope
            from ..repositories.store import execution

            with scope(await asyncio.to_thread(execution, repository)):
                return await asyncio.to_thread(
                    store.observe,
                    t,
                    "webhook",
                    {
                        "provider": provider,
                        "repository": repository,
                        "id": delivery,
                        "event": event,
                        "digest": hashlib.sha256(raw).hexdigest(),
                    },
                )
        return await asyncio.to_thread(
            store.observe,
            t,
            "webhook",
            {
                "provider": provider,
                "repository": repository,
                "id": delivery,
                "event": event,
                "digest": hashlib.sha256(raw).hexdigest(),
            },
        )
    except SignatureError as exc:
        raise HTTPException(403, str(exc)) from None
    except (ValueError, KeyError, TypeError, ValidationError):
        raise HTTPException(422, "Malformed ticket payload or conflicting delivery ID") from None

import asyncio
import os
from contextlib import asynccontextmanager
from typing import Annotated, Literal
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, ConfigDict, Field, model_validator
from temporalio.client import Client, WorkflowExecutionStatus
from temporalio.common import WorkflowIDReusePolicy
from temporalio.exceptions import WorkflowAlreadyStartedError
from temporalio.service import RPCError, RPCStatusCode

from .domain import digest
from .live.catalog import model_catalog, resolve_selection
from .live.models import PROVIDERS
from .live.policy import GateError
from .live.url_policy import validate_endpoint_url
from .repositories.models import ModelSelection
from .storage import (
    connection,
    delete_custom_model,
    delete_model_endpoint,
    diagnostic_events,
    get_merge_policy,
    get_model_profile,
    get_snapshot,
    list_model_endpoints,
    list_snapshots,
    runner_health,
    save_custom_model,
    save_merge_policy,
    save_model_endpoint,
    save_model_profile,
    trace_overlay,
)


class Requirement(BaseModel):
    title: str = Field(min_length=3, max_length=120)
    requirement: str = Field(min_length=10, max_length=4000)
    criteria: list[str] = Field(min_length=1, max_length=12)
    scenario: Literal["success", "repair", "blocked", "empty_tests"] = "success"
    budget: int = Field(default=20, ge=1, le=100)

    @model_validator(mode="after")
    def nonempty(self):
        if not self.title.strip() or not self.requirement.strip():
            raise ValueError("Requirement fields cannot be blank")
        if any(not c.strip() or len(c) > 500 for c in self.criteria):
            raise ValueError("Acceptance criteria must contain 1–500 characters")
        return self


class Command(BaseModel):
    command_id: UUID
    expected_revision: int = Field(ge=0)
    action: Literal[
        "approve_plan",
        "cancel",
        "revise",
        "accept_review",
        "discuss_plan",
        "require_manual_merge",
        "retry_reviews",
    ]
    confirmed: bool = Field(default=False, strict=True)
    plan_digest: str | None = Field(default=None, max_length=64)
    message: str | None = Field(default=None, min_length=1, max_length=2000)
    candidate: str | None = Field(default=None, max_length=100)
    requirement: str | None = Field(default=None, min_length=10, max_length=4000)
    criteria: list[str] | None = Field(default=None, min_length=1, max_length=12)

    @model_validator(mode="after")
    def revision_fields(self):
        if self.action == "discuss_plan" and (not self.message or not self.message.strip()):
            raise ValueError("Enter a question or requested plan change")
        if self.action == "revise":
            if not self.requirement or not self.requirement.strip() or not self.criteria:
                raise ValueError("Revision requires requirement and criteria")
            if any(not c.strip() or len(c) > 500 for c in self.criteria):
                raise ValueError("Invalid acceptance criterion")
        return self


class ProfileUpdate(BaseModel):
    selection: ModelSelection
    expected_revision: int = Field(ge=0)


class MergePolicyUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Literal["manual", "automatic"]
    expected_revision: int = Field(ge=0)


class CustomModelInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider: Literal["openai", "anthropic", "gemini", "openai_compatible"]
    model: str = Field(min_length=1, max_length=120)
    reasoning_effort: Literal["low", "medium", "high"] | None = None
    endpoint_id: str | None = Field(
        default=None, min_length=1, max_length=40, pattern=r"^[a-z0-9][a-z0-9_-]*$"
    )
    display_label: str | None = Field(default=None, max_length=80)


class ModelEndpointInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(min_length=1, max_length=40, pattern=r"^[a-z0-9][a-z0-9_-]*$")
    display_name: str = Field(min_length=1, max_length=80)
    base_url: str = Field(min_length=8, max_length=256)
    auth_required: bool = True


class ModelProbeInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["discover", "check", "json_smoke"] = "discover"
    provider: Literal["openai", "anthropic", "gemini", "openai_compatible"]
    model: str | None = Field(default=None, max_length=120)
    endpoint_id: str | None = Field(default=None, max_length=40)
    reasoning_effort: Literal["low", "medium", "high"] | None = None
    confirmed: bool = False


class LiveRequirement(BaseModel):
    model_config = ConfigDict(extra="forbid")
    model_selection: ModelSelection | None = None
    merge_mode: Literal["manual", "repository_default"] | None = None
    plan_approval_mode: Literal["repository_default", "manual", "auto_when_clear"] | None = None
    expected_plan_approval_mode: Literal["manual", "auto_when_clear"] | None = None
    title: str | None = Field(default=None, min_length=3, max_length=120)
    requirement: str | None = Field(default=None, min_length=10, max_length=4000)
    criteria: list[str] | None = Field(default=None, min_length=1, max_length=12)
    issue_number: int | None = Field(default=None, ge=1, le=1000000)

    @model_validator(mode="after")
    def validate_text(self):
        if self.issue_number is None and (
            not (self.title or "").strip()
            or not (self.requirement or "").strip()
            or not self.criteria
            or any(not c.strip() or len(c) > 500 for c in self.criteria)
        ):
            raise ValueError("Requirement and acceptance criteria cannot be blank or oversized")
        return self


@asynccontextmanager
async def lifespan(app: FastAPI):
    if os.environ.get("SDLC_MODE") not in {"simulation", "hybrid"}:
        raise RuntimeError("Select explicit simulation or hybrid mode")
    app.state.temporal = await Client.connect(os.environ.get("TEMPORAL_ADDRESS", "temporal:7233"))
    yield


app = FastAPI(title="SDLC local control plane", lifespan=lifespan)
from .tickets.routes import router as ticket_router

app.include_router(ticket_router)
from .auth import router as auth_router

app.include_router(auth_router)
from .audit import router as audit_router

app.include_router(audit_router)
from .backlog.routes import router as backlog_router

app.include_router(backlog_router)
from .epics.routes import router as epics_router

app.include_router(epics_router)
from .product_owner import router as product_owner_router

app.include_router(product_owner_router)
from .prs.routes import router as pr_router
from .prs.store import overlay as pr_overlay

app.include_router(pr_router)
from .repositories.context import current as repository_current
from .repositories.context import require_ready
from .repositories.context import scope as repository_scope
from .repositories.routes import router as repository_router
from .repositories.store import execution as repository_execution

app.include_router(repository_router)

ALLOWED_ORIGINS = {"http://localhost:4180", "http://127.0.0.1:4180"}


@app.middleware("http")
async def local_only(request: Request, call_next):
    import hmac

    from fastapi.responses import JSONResponse

    from . import auth

    path = request.url.path
    webhook = request.method == "POST" and path in {
        f"{prefix}/{provider}"
        for prefix in ("/api/webhooks", "/v1/webhooks")
        for provider in ("github", "linear", "jira")
    }
    public = (request.method == "GET" and path in {"/v1/health", "/v1/auth/status"}) or (
        request.method == "POST" and path == "/v1/auth/session"
    )
    try:
        auth_mode = auth.mode()
    except HTTPException as exc:
        return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)
    value = None
    if auth_mode == "token" and not public and not webhook:
        value = await asyncio.to_thread(auth.session, request)
        if not value:
            return JSONResponse({"detail": "Operator sign-in required"}, status_code=401)
    if not webhook and request.method not in {"GET", "HEAD", "OPTIONS"}:
        origins = ALLOWED_ORIGINS | set(filter(None, os.environ.get("SDLC_ALLOWED_ORIGINS", "").split(",")))
        if (
            request.headers.get("origin") not in origins
            or request.headers.get("x-sdlc-client") != "local-demo"
        ):
            return JSONResponse({"detail": "Dashboard origin and client header required"}, status_code=403)
        if (
            auth_mode == "token"
            and not public
            and (
                not value
                or not hmac.compare_digest(
                    request.headers.get("x-sdlc-csrf", "").encode(), value["csrf"].encode()
                )
            )
        ):
            return JSONResponse({"detail": "Valid session CSRF token required"}, status_code=403)
    request.state.actor = (
        value["actor"]
        if value
        else {"label": "local-owner" if auth_mode == "local" else "anonymous", "session": None}
    )
    auth.actor.set(request.state.actor)
    selected_repository = request.headers.get("x-sdlc-repository")
    if not selected_repository and os.environ.get("SDLC_REPOSITORY_REGISTRY") == "1":
        from .repositories.models import PILOT

        selected_repository = os.environ.get("TICKET_REPOSITORY") or PILOT
    if selected_repository and not request.url.path.startswith(
        (
            "/api/webhooks/",
            "/v1/webhooks/",
            "/v1/auth/",
            "/v1/repositories",
            "/v1/product-owner",
            "/v1/health",
        )
    ):
        try:
            selected_profile = await asyncio.to_thread(repository_execution, selected_repository)
        except GateError as exc:
            from fastapi.responses import JSONResponse

            return JSONResponse({"detail": str(exc)}, status_code=409)
        with repository_scope(selected_profile):
            response = await call_next(request)
    else:
        response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@app.exception_handler(RequestValidationError)
async def invalid_request(request, exc):
    from fastapi.responses import JSONResponse

    # Validation errors must not echo operator tokens or other submitted secrets.
    return JSONResponse(
        {"detail": [{"loc": e["loc"], "type": e["type"], "msg": e["msg"]} for e in exc.errors()]},
        status_code=422,
    )


@app.exception_handler(GateError)
async def repository_gate_error(request, exc):
    from fastapi.responses import JSONResponse

    return JSONResponse({"detail": str(exc)}, status_code=409)


@app.exception_handler(RPCError)
async def rpc_error(request, exc):
    from fastapi.responses import JSONResponse

    status = 404 if exc.status == RPCStatusCode.NOT_FOUND else 503
    return JSONResponse(
        {
            "detail": "Run not found"
            if status == 404
            else "Workflow service unavailable; retry safely with the same key"
        },
        status_code=status,
    )


@app.get("/v1/health")
async def health(request: Request):
    def database_health():
        with connection() as conn:
            conn.execute("SELECT 1").fetchone()
            return conn.execute("SELECT extversion FROM pg_extension WHERE extname='vector'").fetchone()[0]

    version = await asyncio.to_thread(database_health)
    await request.app.state.temporal.service_client.check_health()
    enabled = os.environ.get("SDLC_MODE") == "hybrid" and (await asyncio.to_thread(runner_health))["ready"]
    return {
        "status": "ok",
        "mode": os.environ.get("SDLC_MODE", "simulation"),
        "pgvector": version,
        "real_agents": enabled,
        "repository_access": enabled,
        "merge_enabled": (await asyncio.to_thread(get_merge_policy))["mode"] == "automatic",
    }


@app.get("/v1/live/status")
async def live_status():
    from .repositories.context import plan_approval_mode

    if os.environ.get("SDLC_MODE") != "hybrid":
        return {"ready": False, "reason": "Live execution is disabled. Configure the opt-in live runner."}
    value = {**await asyncio.to_thread(runner_health), "plan_approval_mode": plan_approval_mode()}
    selected = repository_current.get()
    limits = selected or value.get("model_config") or {}
    value["execution_limit"] = min(10, limits.get("max_calls", 10), limits.get("execution_call_limit", 10))
    if value["ready"] and value["execution_limit"] < 5:
        value.update(
            ready=False,
            reason="At least five calls are required for planning, implementation, tests and both reviews.",
        )
    if selected:
        value["repository"] = selected["repository"]
        value["run_budget_cents"] = selected.get("run_budget_cents")
        if selected["registry_status"] != "ready":
            reason = "Selected repository needs a passing preflight before paid work"
            if value.get("disk_status") == "blocked":
                reason = f"{value['reason']} {reason}"
            value.update(ready=False, reason=reason)
    from .live.ledger import status as spend_status

    value["spending"] = await asyncio.to_thread(spend_status)
    if value["spending"]["status"] == "blocked":
        value.update(
            ready=False, reason="Cumulative spending is blocked. Review System Health before retrying."
        )
    return value


def _effective_live_state(state: dict) -> dict:
    if state.get("ready") and "provider_availability" in state:
        try:
            return {
                **state,
                "model_catalog": model_catalog(
                    provider_availability=state["provider_availability"],
                    base_config=state.get("model_config"),
                ),
            }
        except GateError as exc:
            return {**state, "ready": False, "reason": str(exc)}
    return state


def selected_config(state, selection):
    if not state.get("ready") or not state.get("model_catalog"):
        raise HTTPException(503, "Model configuration unavailable; check the live runner")
    try:
        return resolve_selection(selection, state["model_catalog"], state["model_config"])
    except GateError as exc:
        raise HTTPException(422, str(exc)) from None


@app.get("/v1/model-profile")
async def model_profile():
    state = await asyncio.to_thread(_effective_live_state, await live_status())
    saved = await asyncio.to_thread(get_model_profile)
    catalog = state.get("model_catalog")
    if not catalog:
        # Allow endpoint registration before the first provider is configured.
        catalog = await asyncio.to_thread(model_catalog, provider_availability={}, base_config={"roles": {}})
    return {**saved, "catalog": catalog, "ready": state.get("ready", False)}


@app.post("/v1/model-profile")
async def update_model_profile(body: ProfileUpdate):
    selection = body.selection.model_dump()
    state = await asyncio.to_thread(_effective_live_state, await live_status())
    selected_config(state, selection)
    result = await asyncio.to_thread(save_model_profile, selection, body.expected_revision)
    if result is None:
        raise HTTPException(409, "Model profile changed; reload before saving")
    return result


@app.post("/v1/model-catalog/models", status_code=201)
async def add_custom_model(body: CustomModelInput):
    model_name = body.model.strip()
    if not model_name or model_name != body.model or body.provider not in PROVIDERS:
        raise HTTPException(422, "Provide a valid provider and model ID without surrounding spaces")
    if body.reasoning_effort and body.provider != "openai":
        raise HTTPException(422, "Reasoning effort is only supported for OpenAI models")
    if body.provider == "openai_compatible":
        if not body.endpoint_id:
            raise HTTPException(422, "Select a registered OpenAI-compatible endpoint")
        endpoints = {ep["id"]: ep for ep in await asyncio.to_thread(list_model_endpoints)}
        if body.endpoint_id not in endpoints:
            raise HTTPException(422, "Selected OpenAI-compatible endpoint is not registered")
    elif body.endpoint_id:
        raise HTTPException(422, "Endpoint ID is only valid for openai_compatible models")
    model_id = digest(
        {
            "provider": body.provider,
            "model": model_name,
            "reasoning_effort": body.reasoning_effort,
            "endpoint_id": body.endpoint_id,
        }
    )[:24]
    item = await asyncio.to_thread(
        save_custom_model,
        model_id,
        body.provider,
        model_name,
        body.reasoning_effort,
        body.endpoint_id,
        body.display_label.strip() if body.display_label else None,
    )
    return item


@app.delete("/v1/model-catalog/models/{model_id}")
async def remove_custom_model(model_id: str):
    if not await asyncio.to_thread(delete_custom_model, model_id):
        raise HTTPException(404, "Custom model not found")
    return {"deleted": model_id}


@app.post("/v1/model-catalog/endpoints", status_code=201)
async def add_model_endpoint(body: ModelEndpointInput):
    try:
        safe_url = validate_endpoint_url(body.base_url)
    except GateError as exc:
        raise HTTPException(422, str(exc)) from None
    try:
        return await asyncio.to_thread(
            save_model_endpoint, body.id, body.display_name.strip(), safe_url, body.auth_required
        )
    except GateError as exc:
        raise HTTPException(409, str(exc)) from None


@app.delete("/v1/model-catalog/endpoints/{endpoint_id}")
async def remove_model_endpoint(endpoint_id: str):
    if not await asyncio.to_thread(delete_model_endpoint, endpoint_id):
        raise HTTPException(404, "Endpoint not found")
    return {"deleted": endpoint_id}


@app.post("/v1/model-catalog/probe")
async def probe_model_catalog(body: ModelProbeInput, request: Request):
    if os.environ.get("SDLC_MODE") != "hybrid":
        raise HTTPException(503, "Live runner is disabled; enable hybrid mode to probe providers")
    probe_req: dict = {"action": body.action, "provider": body.provider}
    if body.model:
        probe_req["model"] = body.model.strip()
    if body.reasoning_effort:
        probe_req["reasoning_effort"] = body.reasoning_effort
    if body.confirmed:
        probe_req["confirmed"] = True
    if body.provider == "openai_compatible":
        if not body.endpoint_id:
            raise HTTPException(422, "Select a registered endpoint to probe")
        endpoints = {ep["id"]: ep for ep in await asyncio.to_thread(list_model_endpoints)}
        ep = endpoints.get(body.endpoint_id)
        if not ep:
            raise HTTPException(422, "Endpoint is not registered")
        probe_req["endpoint_id"] = ep["id"]
        probe_req["base_url"] = ep["base_url"]
        probe_req["auth_required"] = ep.get("auth_required", True)
    try:
        result = await request.app.state.temporal.execute_workflow(
            "ModelProbeWorkflow",
            probe_req,
            id="model-probe-" + str(uuid4()),
            task_queue="sdlc-live",
        )
    except Exception:  # noqa: BLE001 -- redact transport details
        raise HTTPException(503, "Model probe unavailable; check that live-worker is running") from None
    if not result.get("ok"):
        raise HTTPException(422, result.get("error", "Model probe failed"))
    return result


@app.get("/v1/merge-policy")
async def merge_policy():
    return await asyncio.to_thread(get_merge_policy)


@app.post("/v1/merge-policy/check")
async def check_merge_policy(request: Request):
    if not (await live_status()).get("ready"):
        raise HTTPException(503, "Live runner unavailable; merge prerequisites cannot be verified")
    try:
        return await request.app.state.temporal.execute_workflow(
            "MergeCapabilityWorkflow",
            {},
            id="merge-capability-" + str(uuid4()),
            task_queue="sdlc-live",
        )
    except Exception:  # noqa: BLE001 -- redact integration failures
        raise HTTPException(503, "Merge prerequisite check unavailable; policy was not changed") from None


@app.post("/v1/merge-policy")
async def update_merge_policy(body: MergePolicyUpdate, request: Request):
    if body.mode == "automatic":
        capability = await check_merge_policy(request)
        if not capability.get("ready"):
            raise HTTPException(422, capability.get("reason", "Automatic merge prerequisites are missing"))
    result = await asyncio.to_thread(save_merge_policy, body.mode, body.expected_revision)
    if result is None:
        raise HTTPException(409, "Merge policy changed; reload before saving")
    return result


def _require_confirmed_plan_approval(expected):
    from .repositories.context import plan_approval_mode

    if expected is not None and expected != plan_approval_mode():
        raise HTTPException(
            409, "Repository plan approval changed. Review the current policy before starting."
        )


@app.post("/v1/live/runs", status_code=202)
async def create_live(body: LiveRequirement, request: Request, idempotency_key: Annotated[UUID, Header()]):
    if os.environ.get("SDLC_MODE") != "hybrid":
        raise HTTPException(503, "Live execution is disabled")
    if body.issue_number:
        from .tickets.routes import broker

        _require_confirmed_plan_approval(body.expected_plan_approval_mode)
        result = await broker(request, {"action": "import_start", "number": body.issue_number})
        if not result.get("id"):
            raise HTTPException(422, result.get("readiness", {}).get("reasons", "Ticket is not ready"))
        return {"id": result["id"], "mode": "live", "intake_status": result["outcome"]}
    selected_profile = await asyncio.to_thread(require_ready)
    data = body.model_dump()
    if selected_profile:
        data["repository"] = selected_profile["repository"]
    if data["merge_mode"] is None:
        del data["merge_mode"]
    if data["plan_approval_mode"] is None:
        del data["plan_approval_mode"]
    if data["expected_plan_approval_mode"] is None:
        del data["expected_plan_approval_mode"]
    if data["model_selection"] is None:
        del data["model_selection"]
    run_id = "live-" + str(uuid5(NAMESPACE_URL, str(idempotency_key)))
    existing = await asyncio.to_thread(get_snapshot, run_id)
    if existing:
        if existing["request_digest"] != digest(data):
            raise HTTPException(409, "Idempotency key belongs to different input")
        from . import dispatch as direct_dispatch

        await direct_dispatch.dispatch_one(request.app.state.temporal, run_id)
        intent = await asyncio.to_thread(direct_dispatch.get, run_id)
        if intent and intent["status"] == "conflict":
            raise HTTPException(409, intent["reason"])
        return {"id": run_id, "mode": "live"}
    from . import dispatch as direct_dispatch

    intent = await asyncio.to_thread(direct_dispatch.get, run_id)
    if intent:
        if intent["request_digest"] != digest(data):
            raise HTTPException(409, "Idempotency key belongs to different input")
        await direct_dispatch.dispatch_one(request.app.state.temporal, run_id)
        return {
            "id": run_id,
            "mode": "live",
            "dispatch_status": (await asyncio.to_thread(direct_dispatch.get, run_id))["status"],
        }
    if body.plan_approval_mode in {None, "repository_default"}:
        _require_confirmed_plan_approval(body.expected_plan_approval_mode)
    state = await asyncio.to_thread(_effective_live_state, await live_status())
    if not state["ready"]:
        raise HTTPException(503, state["reason"])
    saved = await asyncio.to_thread(get_model_profile)
    selection = (
        data.get("model_selection") or saved["selection"] or state.get("model_catalog", {}).get("defaults")
    )
    config = selected_config(state, selection)
    from .live.spending import reservation

    try:
        reservation(selected_profile or {}, config)
    except GateError as exc:
        raise HTTPException(422, str(exc)) from None
    dispatch = {**data, "_model_config": config, "_request_digest": digest(data)}
    if data.get("plan_approval_mode") in {"manual", "auto_when_clear"}:
        dispatch["_plan_approval_mode"] = data["plan_approval_mode"]
    if selected_profile:
        dispatch["_repository_profile"] = selected_profile
        dispatch["_merge_policy"] = {"mode": "manual", "revision": 0}
    if "merge_mode" in data and not selected_profile:
        policy = await asyncio.to_thread(get_merge_policy)
        dispatch["_merge_policy"] = (
            policy if data["merge_mode"] == "repository_default" else {**policy, "mode": "manual"}
        )
    from . import dispatch as direct_dispatch

    try:
        queued = await asyncio.to_thread(direct_dispatch.enqueue, run_id, digest(data), dispatch)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from None
    if not queued:
        raise HTTPException(409, "Another live run owns this repository. Finish or cancel it first.")
    await direct_dispatch.dispatch_one(request.app.state.temporal, run_id)
    intent = await asyncio.to_thread(direct_dispatch.get, run_id)
    if intent["status"] == "conflict":
        raise HTTPException(409, intent["reason"])
    return {"id": run_id, "mode": "live", "dispatch_status": intent["status"]}


def _run_summary(snapshot: dict) -> dict:
    from .analytics import classify_stop_reason
    from .analytics_pricing import recorded_cost_range, run_cost

    state = trace_overlay(pr_overlay(snapshot))
    reason = classify_stop_reason(state)
    if reason and state.get("state") == "needs_attention":
        state = {**state, "stop_reason": {"code": reason[0], "label": reason[1]}}
    if state.get("model_usage"):
        state = {
            **state,
            "estimated_cost_usd": run_cost(state),
            "recorded_cost_range_usd": recorded_cost_range(state),
        }
    return state


@app.get("/v1/runs")
async def runs():
    from .repositories.context import selected
    from .repositories.models import PILOT

    repo = selected()
    return await asyncio.to_thread(
        lambda: [
            _run_summary(s)
            for s in list_snapshots()
            if not repo or s.get("mode") != "live" or s.get("repository", PILOT) == repo
        ]
    )


@app.post("/v1/runs", status_code=202)
async def create(body: Requirement, request: Request, idempotency_key: Annotated[UUID, Header()]):
    data = body.model_dump()
    from .repositories.context import selected

    data["_repository"] = selected() or os.environ.get("TICKET_REPOSITORY", "example/task-tracker-pilot")
    run_id = "sim-" + str(uuid5(NAMESPACE_URL, str(idempotency_key)))
    client = request.app.state.temporal
    try:
        handle = await client.start_workflow(
            "SimulationWorkflow",
            data,
            id=run_id,
            task_queue="sdlc-simulation",
            id_reuse_policy=WorkflowIDReusePolicy.REJECT_DUPLICATE,
        )
    except WorkflowAlreadyStartedError:
        handle = client.get_workflow_handle(run_id)
        description = await handle.describe()
        state = (
            await handle.result()
            if description.status == WorkflowExecutionStatus.COMPLETED
            else await handle.query("snapshot")
        )
        if state and state["request_digest"] != digest(data):
            raise HTTPException(409, "Idempotency key belongs to different input")
        if not state:
            raise HTTPException(409, "Run is initializing; retry with the same key")
    return {"id": run_id, "mode": "simulation"}


_TERMINAL_SNAPSHOT_STATES = {
    "pr_opened",
    "merged",
    "pr_merged",
    "pr_closed_unmerged",
    "merge_unconfirmed",
    "needs_attention",
    "cancelled",
    "expired",
    "reviewed",
}


@app.get("/v1/runs/{run_id}")
async def get_run(run_id: str, request: Request):
    handle = request.app.state.temporal.get_workflow_handle(run_id)
    try:
        desc = await handle.describe()
    except RPCError as exc:
        if exc.status == RPCStatusCode.NOT_FOUND:
            archived = await asyncio.to_thread(get_snapshot, run_id)
            if (
                archived
                and (archived.get("recovery_of") or archived.get("dispatch_status"))
                and archived["state"] == "queued"
            ):
                return {**archived, "workflow_status": "queued"}
            if archived and archived.get("state") in _TERMINAL_SNAPSHOT_STATES:
                state = await asyncio.to_thread(_run_summary, archived)
                return {**state, "workflow_status": "completed"}
        raise
    if desc.status == WorkflowExecutionStatus.COMPLETED:
        state = await handle.result()
    else:
        state = await handle.query("snapshot")
    if not state:
        raise HTTPException(503, "Run is initializing")
    state = await asyncio.to_thread(_run_summary, state)
    return {**state, "workflow_status": desc.status.name.lower()}


@app.post("/v1/runs/{run_id}/commands")
async def apply_command(run_id: str, body: Command, request: Request):
    handle = request.app.state.temporal.get_workflow_handle(run_id)
    desc = await handle.describe()
    if desc.status != WorkflowExecutionStatus.RUNNING:
        raise HTTPException(409, "Workflow is closed; refresh its final state")
    # Workflow-level command deduplication checks payload equality, unlike a blind update-ID replay.
    from .auth import actor

    if body.action == "retry_reviews" and not (await live_status()).get("ready"):
        raise HTTPException(503, "Live runner unavailable. Review retry paused.")
    # Keep command fingerprints from before retry confirmation was added.
    command = body.model_dump(mode="json", exclude={"confirmed"} if body.action != "retry_reviews" else set())
    result = await handle.execute_update("act", {**command, "actor": actor.get()})
    if result["status"] == "rejected":
        raise HTTPException(409, result["reason"])
    return result


@app.get("/v1/runs/{run_id}/diagnostics")
async def run_diagnostics(run_id: str):
    if not await asyncio.to_thread(get_snapshot, run_id):
        raise HTTPException(404, "Run not found")
    return {"events": await asyncio.to_thread(diagnostic_events, run_id), "limit": 500, "retention_days": 7}


@app.get("/v1/operations")
async def operations(request: Request):
    from .operations import health

    return await health(request.app.state.temporal)


from .analytics import router as analytics_router

app.include_router(analytics_router)

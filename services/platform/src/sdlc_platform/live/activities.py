import hashlib
import json
import os
import re
import time
from functools import wraps
from pathlib import Path

from pydantic import ValidationError
from temporalio import activity
from temporalio.exceptions import ApplicationError

from ..stacks import PYTHON, SOURCE_SUFFIXES, adapter, get_adapter, is_test
from . import diagnostics, prompts, tracing
from .acceptance_contract import validate_title_examples
from .baseline import enforce_baseline_evidence
from .catalog import validate_model_access, validate_run_configuration
from .models import InvalidProviderOutput, Model, configuration, model_payload
from .policy import (
    Changes,
    EditFormatError,
    GateError,
    ImplementationChanges,
    LocalModelBlock,
    Plan,
    PlanDiscussion,
    RepairChanges,
    RepairProposal,
    Review,
    apply_changes,
    mapped_plan,
    new_tests_collected,
    profile,
    validate_acceptance_repair,
    validate_candidate_size,
    validate_repair,
    verify_evidence,
)
from .providers import GitHub
from .repair_context import (
    REPAIR_TEST_CHECKS,
    STATE_FIXTURE_GUIDANCE,
    candidate_hazards,
    reported_test_failures,
    state_fixture_issues,
)
from .sandbox import CodeCheckError, image_id, supports_repair_focus, verify
from .task_contracts import CREATE_TASK, contract_for, select_contract

_REVIEW_STATUS_ALIASES = {
    "pass": "passed",
    "passed": "passed",
    "fail": "failed",
    "failed": "failed",
    "inconclusive": "inconclusive",
}


def _stringify_item(item):
    if isinstance(item, dict):
        return " | ".join(f"{k}: {v}" for k, v in item.items() if v not in (None, ""))
    if isinstance(item, str):
        return item.strip()
    return item


def _normalize_plan(value):
    if not isinstance(value, dict):
        return value
    cleaned = {
        k: v
        for k, v in value.items()
        if k in {"steps", "risks", "questions", "decisions", "acceptance_tests", "change_kind"}
    }
    for field in ("steps", "risks", "decisions"):
        if isinstance(cleaned.get(field), list):
            cleaned[field] = [_stringify_item(item) for item in cleaned[field]]
    return cleaned


def _normalize_changes(value, *, allowed_keys: set[str]):
    if not isinstance(value, dict):
        return value
    cleaned = {k: v for k, v in value.items() if k in allowed_keys}
    if isinstance(cleaned.get("summary"), str):
        cleaned["summary"] = cleaned["summary"].strip()[:2000]
    if isinstance(cleaned.get("diagnosis"), str):
        cleaned["diagnosis"] = cleaned["diagnosis"].strip()[:4000]
    if isinstance(cleaned.get("files"), list):
        cleaned["files"] = [
            {
                "path": f["path"].strip().removeprefix("./")
                if isinstance(f.get("path"), str)
                else f.get("path"),
                "content": f.get("content"),
            }
            if isinstance(f, dict)
            else f
            for f in cleaned["files"]
        ]
    return cleaned


def _normalize_review(value):
    if not isinstance(value, dict):
        return value
    cleaned = {
        k: v for k, v in value.items() if k in {"status", "summary", "findings", "advisories", "criteria"}
    }
    if isinstance(cleaned.get("status"), str):
        norm = cleaned["status"].strip().lower()
        cleaned["status"] = _REVIEW_STATUS_ALIASES.get(norm, norm)
    if isinstance(cleaned.get("summary"), str):
        cleaned["summary"] = cleaned["summary"].strip()[:4000]
    for field in ("findings", "advisories", "criteria"):
        if isinstance(cleaned.get(field), list):
            cleaned[field] = [_stringify_item(item) for item in cleaned[field]]
    return cleaned


def _unused_acceptance_test_path(candidate: dict[str, str], repo_profile: dict, title: str) -> str:
    stack_id = adapter(repo_profile)
    ws_root = repo_profile.get("workspace_root", "")
    prefix = f"{ws_root}/" if ws_root else ""
    # Endpoint requirements often include a whole paragraph after the route.
    endpoint = re.match(r"\s*(GET|PUT|POST|PATCH|DELETE)\s+(/[^\s?#]+)", title, re.IGNORECASE)
    if endpoint:
        route = re.sub(r"\{[^/{}]+\}", "", endpoint[2])
        title = f"{endpoint[1]} {route}"
    words = re.findall(r"[a-z0-9]+", title.lower())
    slug = "_".join(words)
    if len(slug) > 32:
        slug = slug[:33].rpartition("_")[0] or slug[:32]
    slug = slug or "feature"
    stem = (
        f"{prefix}tests/test_acceptance_{slug}" if stack_id == PYTHON else f"{prefix}tests/acceptance_{slug}"
    )
    ext = ".py" if stack_id == PYTHON else ".test.ts"
    path = f"{stem}{ext}"
    n = 2
    while path in candidate:
        path = f"{stem}_{n}{ext}"
        n += 1
    return path


def guarded(fn):
    @activity.defn(name=fn.__name__)
    @wraps(fn)
    def call(request: dict) -> dict:
        info = activity.info()
        token = diagnostics.begin(
            run_id=info.workflow_id,
            workflow_run_id=info.workflow_run_id,
            activity_id=info.activity_id,
            activity=fn.__name__,
            attempt=info.attempt,
        )
        started = time.monotonic()
        ref = diagnostics.emit("activity_started")
        try:
            from ..repositories.context import require_ready, scope

            if request.get("_base_references") is True:
                base = request["context"]["files"]
                request = {
                    **request,
                    "files": {k: base[k] if v is None else v for k, v in request["files"].items()},
                }
            selected_profile = (
                request.get("_repository_profile")
                or request.get("context", {}).get("profile")
                or request.get("profile")
            )
            if os.environ.get("SDLC_REPOSITORY_REGISTRY") == "1" and not (selected_profile or {}).get(
                "registry_revision"
            ):
                from ..repositories.store import execution

                repository = (
                    (selected_profile or {}).get("repository")
                    or request.get("_external_ticket", {}).get("repository")
                    or profile()["repository"]
                )
                selected_profile = execution(repository, ready=True)
            selected_repo = (selected_profile or {}).get("repository") or profile().get("repository")
            if fn.__name__ == "live_prepare":
                tracing.ensure_root_run(
                    info.workflow_id,
                    repository=selected_repo,
                    title=request.get("title"),
                    mode="live",
                    metadata={"stack_adapter": adapter(selected_profile or profile())},
                )
            with tracing.activity_span(
                info.workflow_id,
                fn.__name__,
                attempt=info.attempt,
                repository=selected_repo,
                inputs={"activity": fn.__name__, "attempt": info.attempt},
            ) as span:
                if selected_profile and selected_profile.get("registry_revision"):
                    with scope(selected_profile):
                        require_ready()
                        result = fn(request)
                else:
                    result = fn(request)
                if result.get("error"):
                    span.set_error(str(result["error"]))
                else:
                    span.set_outputs({"status": "ok", "has_usage": bool(result.get("usage"))})
            if result.get("error"):
                result["error"] += f" [diagnostic: {ref}]"
                diagnostics.emit("activity_failed", duration_ms=diagnostics.elapsed(started))
            else:
                diagnostics.emit("activity_completed", duration_ms=diagnostics.elapsed(started))
            return result
        except Exception as exc:  # noqa: BLE001 -- retain safe stack metadata, never raw exception inputs
            diagnostics.failure(exc)
            diagnostics.emit("activity_failed", duration_ms=diagnostics.elapsed(started))
            reason = str(exc) if isinstance(exc, GateError) else f"{fn.__name__}: {type(exc).__name__}"
            raise ApplicationError(
                f"{reason} [diagnostic: {ref}]",
                type="StudioLocalModelBlockV1" if isinstance(exc, LocalModelBlock) else None,
                non_retryable=fn.__name__ != "live_publish",
            ) from None
        finally:
            diagnostics.end(token)

    return call


CONCURRENCY_GUIDANCE = (
    "For a concurrency test, start one application lifespan/client fixture before seeding shared state. "
    "Do not enter a new TestClient(app) context in each thread: startup hooks can reset the store. "
    "Send concurrent requests through the same running application; synchronize their start and collect "
    "all futures so thread exceptions fail the test. At 999 of 1000 slots, assert exactly one HTTP 201, "
    "19 HTTP 503 responses for 20 requests, exactly 1000 stored tasks, and preservation of seeded tasks. "
    "Never make assertions tautological by adding expected values to observed results. Reset state between "
    "tests, not between concurrent requests. Inspect lifecycle and fixture effects before changing locking."
)


def model_context(context: dict, files: dict | None = None):
    from ..retrieval import context_source

    try:
        validate_run_configuration(context["model_config"])
        source, retrieval = context_source(context, files)
    except GateError as exc:
        raise LocalModelBlock(str(exc)) from exc
    payload = {
        "retrieval": retrieval,
        "_model_config": context["model_config"],
        "_billing_scope": {
            "repository": context.get("profile", {}).get("repository"),
            "item": (context.get("external_ticket") or {}).get("backlog_item_id"),
        },
        "requirement": context["requirement"],
        "criteria": context["criteria"],
        "source": source,
        "plan": context.get("plan"),
        "repository_policy": context.get("profile", {}),
        "plan_discussion": context.get("discussion", []),
        "base": context["base"]["sha"],
        "verification_guidance": CONCURRENCY_GUIDANCE,
        "trusted_documentation_contract": Path(__file__)
        .with_name("templates")
        .joinpath("task_documentation.py")
        .read_text(),
        "response_contract_guidance": (
            "Required response fields are id, title and status; the requirement does not forbid other "
            "response fields. Check required-field inclusion, never exact set equality. The INPUT alone "
            "must have exactly one title field. Do not confuse request and response field rules."
        ),
        "state_and_unicode_guidance": (
            "For Starlette/FastAPI, never use monkeypatch.setattr(app.state, ...) or patch.object(app.state, ...). "
            "Starlette stores attributes outside __dict__. Use a fixture that saves original = app.state.task_store, "
            "sets a fresh store, yields inside try, and restores app.state.task_store = original in finally. "
            "Do not change production state management to work around test teardown. "
            "Do not rebind shared collection objects that tests or dependencies import directly; clear in place "
            "under their lock, or use consistent application-instance state access. Valid emoji test strings "
            "must use actual Unicode scalar values, not UTF-16 surrogate pairs in Python literals."
        ),
    }
    if context.get("recovery"):
        payload["recovery"] = context["recovery"]
    if context.get("epic_risks"):
        payload["epic_risks"] = context["epic_risks"]
    if context.get("epic_scope"):
        payload["approved_epic_snapshot"] = context["epic_scope"]
    stack_spec = get_adapter(adapter(context.get("profile", {})))
    payload["stack_guidance"] = stack_spec.format_guidance(context.get("profile", {}))
    if not stack_spec.include_python_state_guidance:
        payload.pop("state_and_unicode_guidance", None)
    payload["task_contract"] = contract_for(context)
    if contract_for(context) != CREATE_TASK:
        for key in ("verification_guidance", "trusted_documentation_contract", "response_contract_guidance"):
            payload.pop(key, None)
    return payload


def _activity_completion(role, instructions, payload):
    try:
        return Model().complete(role, instructions, payload)
    except InvalidProviderOutput as exc:
        # Keep the activity's normal invalid-result handling and billing metadata.
        return {}, {**exc.record, "output_rejected": True}


@guarded
def live_prepare(request: dict) -> dict:
    if (request.get("_repository_profile") or profile()).get("max_calls", 10) < 5:
        raise GateError("Execution budget cannot cover planning, implementation, tests and both reviews")
    if request.get("_merge_policy", {}).get("mode") == "automatic":
        from ..storage import get_merge_policy
        from .merge import capability

        if get_merge_policy() != request["_merge_policy"]:
            raise GateError("Merge policy changed; create a new run")
        prerequisite = capability()
        if not prerequisite["ready"]:
            raise GateError(prerequisite["reason"])
    if request.get("_external_ticket"):
        from ..tickets.broker import fresh_ticket
        from ..tickets.models import readiness
        from ..tickets.store import config as intake_config

        selected_ticket = fresh_ticket(request["_external_ticket"])
        if not readiness(selected_ticket)["ready"]:
            raise GateError("Ticket does not pass deterministic readiness")
        if request.get("_intake_automatic"):
            current = intake_config()
            if (
                current["mode"] != "auto_plan_on_ready_label"
                or current["revision"] != request["_intake_config_revision"]
                or current["trigger_label"] not in selected_ticket.labels
            ):
                raise GateError("Ticket trigger authorization changed before planning")
    selected_config = request.get("_model_config") or configuration()
    validate_run_configuration(selected_config)
    from .spending import reservation

    spending = reservation(profile(), selected_config)
    validate_model_access(selected_config)
    with GitHub() as gh:
        base = gh.base()
        files = gh.files(base["tree"])
        recovery = None
        if request.get("_recovery"):
            from ..prs.recovery import prepare

            recovery = prepare(gh, request["_recovery"], base)
        issue = gh.issue(request["issue_number"]) if request.get("issue_number") else None
    for path, expected in profile()["manifest_hashes"].items():
        if path not in files or hashlib.sha256(files[path].encode()).hexdigest() != expected:
            raise GateError("Dependency manifest changed; re-onboard before execution")
    baseline = verify(files, files, base["sha"])
    if any(e["status"] != "passed" for e in baseline):
        raise GateError("Baseline verification failed; fix onboarding before generating code")
    context = {
        "base": base,
        "retrieval_enabled": os.environ.get("SDLC_REPOSITORY_REGISTRY") == "1",
        "files": files,
        "requirement": request["requirement"],
        "criteria": request["criteria"],
        "issue": None,
        "baseline": baseline,
        "profile": profile(),
        "image": image_id(),
        "model_config": selected_config,
        **({"spending": spending} if spending else {}),
    }
    if recovery:
        context["recovery"] = recovery
    if request.get("_external_ticket"):
        context["external_ticket"] = request["_external_ticket"]
        if scope_snapshot := getattr(selected_ticket, "epic_scope", None):
            context["epic_scope"] = scope_snapshot
        if request["_external_ticket"].get("epic_risks"):
            context["epic_risks"] = request["_external_ticket"]["epic_risks"]
    if "_merge_policy" in request:
        context["merge_policy"] = request["_merge_policy"]
    plan_mode = request.get("_plan_approval_mode") or profile().get("plan_approval_mode", "manual")
    if plan_mode == "auto_when_clear":
        context["plan_approval_mode"] = "auto_when_clear"
    if request.get("issue_number"):
        context["issue"] = issue
        context["requirement"] = context["issue"]["title"] + "\n\n" + context["issue"]["body"]
    with GitHub() as gh:
        gh.fresh(context)
    if request.get("_intake_automatic"):
        # Baseline verification can take minutes; recheck opt-in immediately before paid planning.
        current = intake_config()
        latest_ticket = fresh_ticket(request["_external_ticket"])
        if (
            current["mode"] != "auto_plan_on_ready_label"
            or current["revision"] != request["_intake_config_revision"]
            or current["trigger_label"] not in latest_ticket.labels
        ):
            raise GateError("Ticket trigger authorization changed before paid planning")
    stack_spec = get_adapter(adapter(context["profile"]))
    # Opt-in is limited to a single Python repository and new manual plans.
    target = os.environ.get("SDLC_CRITERION_PILOT_REPOSITORY")
    if (
        target
        and target == context["profile"].get("repository")
        and stack_spec.id == PYTHON
        and plan_mode == "manual"
        and not recovery
    ):
        context["criterion_policy"] = "require_independent_cases_v1"
    context["task_contract"] = (
        stack_spec.default_task_contract
        if stack_spec.id != PYTHON
        else select_contract(context["criteria"], context["profile"].get("repository"))
    )
    value, usage = _activity_completion(
        "planner",
        prompts.get_prompt(
            "planner_create_task" if contract_for(context) == CREATE_TASK else "planner_default"
        ).instructions,
        {
            **model_context(context),
            "output_schema": Plan.model_json_schema(),
            "acceptance_criteria": [
                {"id": f"AC-{i + 1}", "requirement": c} for i, c in enumerate(context["criteria"])
            ],
        },
    )
    from .policy import mapped_plan

    try:
        context["plan"] = mapped_plan(_normalize_plan(value), context["criteria"])
    except (ValidationError, GateError) as exc:
        diagnostics.failure(exc)
        # The provider call completed. Return its usage even when its plan is rejected.
        return {
            "context": context,
            "usage": usage,
            "error": "Planner returned an invalid plan contract. Each AC ID needs one nonempty test group, and blocking questions need impact and no-safe-default explanations.",
        }
    return {"context": context, "usage": usage}


@guarded
def live_discuss_plan(request: dict) -> dict:
    context = request["context"]
    value, usage = _activity_completion(
        "planner",
        prompts.get_prompt("discuss_plan").instructions,
        {
            **model_context(context),
            "owner_message": request["message"],
            "output_schema": PlanDiscussion.model_json_schema(),
            "acceptance_criteria": [
                {"id": f"AC-{i + 1}", "requirement": c} for i, c in enumerate(context["criteria"])
            ],
        },
    )
    try:
        response = PlanDiscussion.model_validate(value)
        plan = mapped_plan(response.plan.model_dump(), context["criteria"])
    except (ValidationError, GateError) as exc:
        diagnostics.failure(exc)
        return {"usage": usage, "error": "Planner discussion returned an invalid plan; no approval accepted."}
    return {
        "plan": plan,
        "answer": response.answer,
        "change_summary": response.change_summary,
        "usage": usage,
    }


@guarded
def live_implement(context: dict) -> dict:
    if context["profile"] != profile() or context["image"] != image_id():
        raise GateError("Execution policy or image changed; reapprove a new run")
    with GitHub() as gh:
        gh.fresh(context)
    stack_id = adapter(context["profile"])
    ws_root = context["profile"].get("workspace_root", "")
    legacy = contract_for(context) == CREATE_TASK
    schema = Changes if legacy else ImplementationChanges
    payload = {
        **model_context(context),
        **(
            {"correction": context["implementation_correction"]}
            if context.get("implementation_correction")
            else {}
        ),
        "existing_paths": sorted(context["files"]),
        "immutable_test_paths": sorted(p for p in context["files"] if is_test(p, stack_id, ws_root)),
        "output_schema": schema.model_json_schema(),
    }
    value, usage = _activity_completion(
        "implementer",
        prompts.get_prompt("implementer_create_task" if legacy else "implementer_default").instructions,
        payload,
    )
    if usage.get("output_rejected"):
        return {
            "error": "Provider returned unusable implementation output. No changes applied. Check the output limit or split the ticket.",
            "stop_code": "incomplete_output",
            "usage": usage,
        }
    try:
        if isinstance(value, dict) and "edits" in value:
            if legacy:
                raise GateError("This contract requires complete files")
            response = ImplementationChanges.model_validate(value)
            # Only expose anchors from files that survived the actual request byte limit.
            sent = json.loads(model_payload(payload, context["model_config"]["max_context_bytes"]))
            changes = response.expand(sent["source"])
        else:
            changes = Changes.model_validate(_normalize_changes(value, allowed_keys={"summary", "files"}))
        files = apply_changes(context["files"], changes, "implementer")
        if not any(is_test(p, stack_id, ws_root) and p not in context["files"] for p in files):
            raise GateError("Implementation must include new unit tests")
        if (context.get("plan") or {}).get("change_kind") == "runtime" and not any(
            files[p] != context["files"].get(p)
            and Path(p).suffix in SOURCE_SUFFIXES[stack_id]
            and not is_test(p, stack_id, ws_root)
            for p in files
        ):
            reason = "Approved runtime change has no changed application source. Include the implementation and its integration with new tests."
            return {
                "error": reason,
                "usage": usage,
                "schema_feedback": reason,
                "stop_code": "missing_runtime_change",
            }
    except ValidationError as exc:
        diagnostics.failure(exc)
        # Send only known schema locations and error codes, never rejected source or input values.
        problems = []
        for problem in exc.errors(include_input=False, include_url=False)[:5]:
            # Extra field names come from the model and can contain arbitrary text.
            location = problem["loc"][:-1] if problem["type"] == "extra_forbidden" else problem["loc"]
            path = ".".join(str(part) for part in location) or "response"
            problems.append(f"{path} ({problem['type']})")
        detail = ", ".join(problems)
        return {
            "error": f"Implementation output violates the schema: {detail}.",
            "schema_feedback": detail,
            "stop_code": "implementation_schema",
            "usage": usage,
        }
    except EditFormatError as exc:
        diagnostics.failure(exc)
        return {
            "error": f"Implementation output violates the edit format: {exc}",
            "schema_feedback": str(exc),
            "stop_code": "implementation_schema",
            "usage": usage,
        }
    except GateError as exc:
        diagnostics.failure(exc)
        return {
            "error": f"Implementation rejected: {exc}",
            "usage": usage,
            "stop_code": "missing_unit_tests"
            if str(exc) == "Implementation must include new unit tests"
            else "implementation_policy",
        }
    return {"files": files, "usage": usage}


@guarded
def live_test_author(request: dict) -> dict:
    candidate = dict(request["files"])
    legacy = contract_for(request["context"]) == CREATE_TASK
    if legacy:
        documentation_path = "tests/test_acceptance_documentation_contract.py"
        if documentation_path in candidate:
            raise GateError("Reserved documentation contract path is already present")
        candidate[documentation_path] = (
            Path(__file__).with_name("templates").joinpath("task_documentation.py").read_text()
        )
    repo_prof = request["context"].get("profile", {})
    stack_id = adapter(repo_prof)
    ws_root = repo_prof.get("workspace_root", "")
    value, usage = _activity_completion(
        "test_author",
        prompts.get_prompt("test_author_create_task" if legacy else "test_author_default").instructions,
        {
            **model_context({**request["context"], "pin_plan_sources": False}, candidate),
            "existing_paths": sorted(candidate),
            "immutable_test_paths": sorted(p for p in candidate if is_test(p, stack_id, ws_root)),
            **(
                {
                    "criterion_guidance": "Write top-level tests named test_ac1_behavior, test_ac2_behavior, etc. "
                    "Each number refers to one acceptance criterion. Assert the actual required behavior. "
                    "Never fabricate evidence for human-only criteria."
                }
                if stack_id == PYTHON
                else {}
            ),
            "suggested_test_path": _unused_acceptance_test_path(
                candidate,
                repo_prof,
                request["context"].get("title") or request["context"].get("requirement", ""),
            ),
            "output_schema": Changes.model_json_schema(),
        },
    )
    try:
        changes = Changes.model_validate(_normalize_changes(value, allowed_keys={"summary", "files"}))
    except ValidationError as exc:
        diagnostics.failure(exc)
        # Never include model text, source, or exception inputs in diagnostic messages.
        codes = sorted({e["type"] for e in exc.errors(include_input=False, include_url=False)})
        return {
            "usage": usage,
            "stop_code": "test_author_schema",
            "error": "Test-agent response schema rejected: " + ", ".join(codes),
        }
    try:
        if legacy:
            validate_title_examples(changes, request["context"]["criteria"])
        files = apply_changes(candidate, changes, "tester")
    except GateError as exc:
        diagnostics.failure(exc)
        return {
            "usage": usage,
            "stop_code": "test_author_policy",
            "error": "Test-agent file policy rejected: " + str(exc),
        }
    return {"files": files, "usage": usage}


def check_candidate(context, files):
    """Recheck staged and recovered files, including changes not produced by apply_changes."""
    validate_candidate_size(files, context["files"])
    for path in context.get("profile", {}).get("manifest_hashes", {}):
        if path not in files or files[path] != context["files"].get(path):
            raise GateError("Dependency manifest changed in candidate. Keep approved dependencies unchanged.")


@guarded
def live_preflight(request: dict) -> dict:
    context = request["context"]
    if context["profile"] != profile() or context["image"] != image_id():
        raise GateError("Execution policy or image changed; approve a new run")
    check_candidate(context, request["files"])
    try:
        files = verify(request["files"], context["files"], "preflight", normalize=True)
        issues = (
            state_fixture_issues(files, context["files"]) if adapter(context["profile"]) == PYTHON else []
        )
        return {"files": files, "issues": issues}
    except CodeCheckError as exc:
        return {"files": exc.files, "issues": exc.issues}


def repair_feedback(failures, files):
    guidance = {
        "STATE-FIXTURE": STATE_FIXTURE_GUIDANCE,
        "E501": "Line exceeds repository length limit. Split string literals into shorter adjacent literals "
        "inside parentheses, accounting for indentation. Parentheses around an unchanged long literal "
        "do not fix it. Wrap comments/docstrings without altering behavior.",
        "B006": "Do not use a mutable data structure (such as [] or {}) as a function argument default. "
        "Use None as the default and initialize a new list/dict inside the function body.",
        "B008": "A function call is used as a parameter default. For FastAPI Body/Depends/Query metadata, "
        "use typing.Annotated: parameter: Annotated[ExistingType, Body(...)] rather than "
        "parameter: ExistingType = Body(...). Preserve metadata and required/optional behavior; "
        "do not simply remove validation or dependency injection.",
        "B016": "Raise an exception instance/class, never a string or other literal. Keep valid Pydantic "
        "ValueError validation. If an exception cannot be JSON-encoded, fix the response handler instead.",
        "invalid-syntax": "Correct Python syntax while preserving the approved behavior.",
        "NODE-SYNTAX": "Correct JavaScript/erasable TypeScript syntax without changing the approved behavior; no JSX or transpilation is available.",
    }
    result = []
    for index, failure in enumerate(failures):
        # The immutable report is sent once in verification_reports.
        item = {k: v for k, v in failure.items() if k not in {"criterion_cases", "test_modules"}}
        item["report_index"] = index  # zero-based index in verification_reports
        if failure.get("code"):
            item["guidance"] = guidance.get(failure["code"], "Resolve this lint rule without suppressing it.")
            lines = files.get(failure.get("path"), "").splitlines()
            line = failure.get("line", 0)
            if isinstance(line, int) and 0 < line <= len(lines):
                item["source_excerpt"] = [
                    {"line": i + 1, "text": lines[i]}
                    for i in range(max(0, line - 3), min(len(lines), line + 3))
                ]
                item["line_length"] = len(lines[line - 1])
        summary = failure.get("summary", "")
        if "root_validator" in summary or "skip_on_failure" in summary:
            item["dependency_hint"] = (
                "The locked pilot uses Pydantic v2. Do not combine v1 root_validator arguments with "
                "v2 model_validator: skip_on_failure is not supported by model_validator. Migrate "
                "the whole validator, including its signature and return value. An after validator "
                "is an instance method returning self; a before validator accepts and returns raw input. "
                "Raise ValueError for invalid input; TypeError propagates instead of becoming HTTP 422."
            )
        if "concurrent" in summary and "TestClient" in summary:
            item["lifecycle_check"] = CONCURRENCY_GUIDANCE
        if "Object of type object is not JSON serializable" in summary:
            item["root_cause_hint"] = (
                "The client cannot encode a Python object() as JSON, so this request never reaches the API. "
                "Use a JSON object (Python dict) for a wrong-type object test; retain rejection/no-mutation assertions."
            )
        elif "is not JSON serializable" in summary:
            item["root_cause_hint"] = (
                "This is a response serialization failure, not evidence that raising ValueError is wrong. "
                "Inspect the application traceback and JSONResponse content. Pydantic error dictionaries "
                "can contain exception objects in ctx. Prefer FastAPI's default validation exception handler "
                "when the requirement does not need customization, or jsonable_encoder on custom error data. "
                "Keep validation exceptions; never replace raise ValueError(message) with raise message."
            )
        if "TestClient' object is not callable" in summary:
            item["fixture_hint"] = (
                "A fixture injected into the test is already a TestClient instance. Use client.post(...), "
                "not client().post(...). Preserve concurrent requests and exact success/rejection counts."
            )
        result.append(item)
    expanded = []
    for item in result:
        nodes = (
            reported_test_failures(item.get("summary", "")) if item.get("kind") in REPAIR_TEST_CHECKS else []
        )
        if nodes:
            for outcome, node in nodes:
                expanded.append(
                    {
                        **item,
                        "test_nodeid": node,
                        "test_outcome": outcome,
                        "summary": "See verification_reports for this failed test's traceback.",
                    }
                )
        else:
            expanded.append(item)
    expanded.extend(candidate_hazards(files))
    # Do not silently omit failures beyond the structured repair contract.
    if len(expanded) > 40:
        raise LocalModelBlock("Too many distinct repair findings; human review required")
    for index, item in enumerate(expanded):
        item["finding_id"] = f"F-{index + 1}"
    return expanded


@guarded
def live_repair(request: dict) -> dict:
    context = request["context"]
    if context["profile"] != profile() or context["image"] != image_id():
        raise GateError("Execution policy or image changed; approve a new run")
    with GitHub() as gh:
        gh.fresh(context)
    feedback = repair_feedback(request["failures"], request["files"])
    protected = set(context["files"]) | set(request["protected_tests"])
    stack_id = adapter(context["profile"])
    root = context["profile"].get("workspace_root", "")
    developer_tests = sorted(
        path for path in request["files"] if path not in protected and is_test(path, stack_id, root)
    )
    stack_spec = get_adapter(adapter(context["profile"]))
    repair_instruction = prompts.get_prompt(stack_spec.repair_prompt_key).instructions
    if stack_spec.append_guidance_to_repair:
        repair_instruction += stack_spec.format_guidance(context["profile"])
    payload = {
        **model_context(context, request["files"]),
        "failures": feedback,
        "verification_reports": request["failures"],
        "protected_tests": sorted(request["protected_tests"]),
        "developer_test_paths": developer_tests,
        "output_schema": RepairProposal.model_json_schema(),
    }
    value, usage = _activity_completion("implementer", repair_instruction, payload)
    try:
        if isinstance(value, dict) and "edits" in value:
            proposal = RepairProposal.model_validate(value)
            sent = json.loads(model_payload(payload, context["model_config"]["max_context_bytes"]))
            changes = proposal.expand(sent["source"])
        else:
            changes = RepairChanges.model_validate(
                _normalize_changes(
                    value, allowed_keys={"summary", "files", "diagnosis", "addressed_findings"}
                )
            )
        validate_repair(changes, len(feedback))
        for change in changes.files:
            suppressions = stack_spec.suppression_pattern
            previous = set(re.findall(suppressions, request["files"].get(change.path, "")))
            if set(re.findall(suppressions, change.content)) - previous:
                raise GateError("Repair cannot add lint or type-check suppressions")
            if is_test(change.path, stack_id, root) and change.path not in developer_tests:
                raise GateError(
                    "Repair can edit only developer-owned tests. Baseline and independent tests are protected."
                )
        # Validate paths and protected source/config boundaries against the original baseline,
        # then overlay only validated replacements on the complete current candidate.
        apply_changes(context["files"], changes, "implementer")
        files = {**request["files"], **{f.path: f.content for f in changes.files}}
        if files == request["files"]:
            raise GateError("Repair made no change. Inspect the failed checks before retrying.")
        validate_candidate_size(files, context["files"])
        return {
            "files": files,
            "usage": usage,
            "diagnosis": changes.diagnosis,
            "addressed_findings": changes.addressed_findings,
        }
    except (ValidationError, GateError) as exc:
        diagnostics.failure(exc)
        if isinstance(value, dict) and value.get("files") == [] and not value.get("edits"):
            target = next((item for item in feedback if item.get("path") in developer_tests), {})
            location = (
                f" Check developer test {target['path']} at line {target.get('line', 'unknown')}."
                if target
                else ""
            )
            return {
                "stop_code": "repair_rejected",
                "error": "Repair returned no edit." + location + " Inspect the failure before retrying.",
                "usage": usage,
            }
        return {
            "stop_code": "repair_rejected",
            "error": f"Repair rejected: {exc}"
            if isinstance(exc, GateError)
            else "Repair output violates the schema or protected-file policy",
            "usage": usage,
        }


@guarded
def live_test_repair(request: dict) -> dict:
    context = request["context"]
    stack_spec = get_adapter(adapter(context["profile"]))
    if not stack_spec.allow_test_repair:
        raise GateError(stack_spec.test_repair_disabled_message)
    if context["profile"] != profile() or context["image"] != image_id():
        raise GateError("Execution policy or image changed; approve a new run")
    allowed = set(request["protected_tests"]) - set(context["files"])
    if not request["failures"] or any(
        f.get("path") not in allowed or not f.get("code") for f in request["failures"]
    ):
        raise GateError("Test repair requires explicit lint findings in its own generated files")
    feedback = [{**f, "finding_id": f"F-{i + 1}"} for i, f in enumerate(request["failures"])]
    value, usage = _activity_completion(
        "test_author",
        prompts.get_prompt("test_repair").instructions,
        {
            **model_context({**context, "pin_plan_sources": False}, request["files"]),
            "failures": feedback,
            "editable_files": sorted(allowed),
            "output_schema": RepairChanges.model_json_schema(),
        },
    )
    try:
        changes = RepairChanges.model_validate(
            _normalize_changes(value, allowed_keys={"summary", "files", "diagnosis", "addressed_findings"})
        )
        validate_repair(changes, len(feedback))
        validate_acceptance_repair(request["files"], changes, allowed, request["failures"])
        files = {**request["files"], **{f.path: f.content for f in changes.files}}
        validate_candidate_size(files, context["files"])
        return {"files": files, "usage": usage, "diagnosis": changes.diagnosis}
    except (ValidationError, GateError) as exc:
        diagnostics.failure(exc)
        return {
            "stop_code": "repair_rejected",
            "error": f"Acceptance repair rejected: {exc}"
            if isinstance(exc, GateError)
            else "Acceptance repair exceeded the permitted lint-only edits; human review required",
            "usage": usage,
        }


@guarded
def live_seal(request: dict) -> dict:
    check_candidate(request["context"], request["files"])
    with GitHub() as gh:
        gh.fresh(request["context"])
        changed = {p: c for p, c in request["files"].items() if request["context"]["files"].get(p) != c}
        if not changed:
            raise GateError("No changes produced")
        return {
            "candidate": gh.commit(
                request["context"]["base"], changed, request["run_id"], request["timestamp"]
            )
        }


@guarded
def live_tests(request: dict) -> dict:
    image = image_id()
    if request["context"]["image"] != image:
        raise GateError("Sandbox image differs from the approved plan")
    focus = request.get("repair_focus")
    focused = focus in REPAIR_TEST_CHECKS and supports_repair_focus(image)
    args = (request["files"], request["context"]["files"], request["candidate"])
    evidence = verify(*args, focus=focus) if focused else verify(*args)
    enforce_baseline_evidence(evidence, request["context"].get("baseline", []))
    if (not focused or focus == "unit_tests") and not new_tests_collected(
        request["files"], request["context"]["files"], evidence
    ):
        for item in evidence:
            if item["kind"] == "unit_tests":
                item["status"] = "failed"
                item["collection_error"] = "One or more generated test files collected no tests."
                # Keep the import/collection traceback: it is the cause, not an empty suite.
                item["summary"] = (item.get("summary", "") + "\n" + item["collection_error"]).strip()
    if request.get("independent_tests") and adapter(request["context"].get("profile", {})) == PYTHON:
        from .criterion_results import annotate

        annotate(request, evidence)
    return {"evidence": evidence, "focused": True} if focused else {"evidence": evidence}


def contract_review_hints(context: dict, files: dict) -> list[dict]:
    """Flag possible extension conflicts in new Python tests, never decide correctness."""
    profile = context.get("profile", {})
    hints = []
    for path, content in sorted(files.items()):
        if (
            path in context["files"]
            or not is_test(path, adapter(profile), profile.get("workspace_root", ""))
            or not path.endswith(".py")
        ):
            continue
        for number, line in enumerate(content.splitlines(), 1):
            if re.match(
                r"\s*assert\s+(?:len\((?:parameters|params)\)\s*==\s*\d+|set\((?:parameters|params)\)\s*==\s*\{)",
                line,
            ):
                reason = "Closed parameter list"
            elif re.search(r"""\[["']4\d\d["']\]""", line) and "schema" in content and "detail" in content:
                reason = (
                    "Check that error schema tests resolve references and validate required variants "
                    "when optional filters add anyOf or oneOf responses. Keep existing runtime assertions."
                )
            elif "readme" in line.lower() and (
                ("re.split(" in line and " in " in line)
                or re.search(r"""readme\.(?:index|find|split)\(\s*['"][^#'"]*/""", line, re.IGNORECASE)
            ):
                reason = (
                    "Check that README examples are scoped by heading and method, not the first route mention"
                )
            elif re.match(r"\s*for\s+[^:]+in\s+paths\.items\(\)", line):
                reason = "Check whether this assertion applies to every route"
            else:
                continue
            hints.append({"path": path, "line": number, "reason": reason})
            if len(hints) == 8:
                return hints
    return hints


@guarded
def live_review(request: dict) -> dict:
    kind = request["kind"]
    if kind not in {"code_review", "security_review"}:
        raise GateError("Unknown review role")
    review_context = dict(request["context"], pin_plan_sources=False)
    hints = contract_review_hints(review_context, request["files"]) if kind == "code_review" else []
    if review_context.get("retrieval_enabled"):
        review_context["base"] = {"sha": request["candidate"]}
        review_context["files"] = request["files"]
        review_context["retrieval_required_paths"] = [
            p for p, c in request["files"].items() if c != request["context"]["files"].get(p)
        ]
    value, usage = _activity_completion(
        kind,
        prompts.get_prompt(kind).instructions,
        {
            **model_context(review_context, request["files"]),
            **({"contract_review_hints": hints} if hints else {}),
            "baseline_source": {
                p: c
                for p, c in request["context"]["files"].items()
                if p != "uv.lock" and c != request["files"].get(p)
            },
            "criteria_count": len(request["context"]["criteria"]),
            "output_schema": Review.model_json_schema(),
        },
    )
    try:
        review = Review.model_validate(_normalize_review(value))
        if len(review.criteria) != len(request["context"]["criteria"]):
            raise GateError("Review did not assess every acceptance criterion")
    except (ValidationError, GateError) as exc:
        diagnostics.failure(exc)
        # A completed provider call is chargeable even if its evidence is invalid.
        # Preserve usage and an explicit inconclusive result; never accept it as a pass.
        return {
            "evidence": {
                "kind": kind,
                "candidate": request["candidate"],
                "tests": None,
                "status": "inconclusive",
                "summary": "Reviewer returned invalid or incomplete evidence.",
                "findings": [],
                "advisories": [],
                "criteria": [],
                "reviewer": usage,
            },
            "usage": usage,
        }
    if review.findings and review.status == "passed":
        review.status = "failed"
    return {
        "evidence": {
            **review.model_dump(),
            "kind": kind,
            "candidate": request["candidate"],
            "tests": None,
            "reviewer": usage,
        },
        "usage": usage,
    }


@guarded
def live_publish(request: dict) -> dict:
    validate_run_configuration(request["context"]["model_config"])
    if request["context"]["profile"] != profile() or request["context"]["image"] != image_id():
        raise GateError("Execution policy or image changed; publication blocked")
    if request["context"].get("criterion_policy"):
        from .criterion_results import pilot_eligible

        if not pilot_eligible(request["evidence"], request["candidate"], len(request["context"]["criteria"])):
            raise GateError(
                "Independent criterion evidence missing. Review unmapped or manual criteria before replanning."
            )
    if not verify_evidence(request["evidence"], request["candidate"]):
        raise GateError("Required candidate-bound evidence is missing or failed")
    context = request["context"]
    if context.get("recovery"):
        from .task_contracts import approval_digest

        if approval_digest(context) != request["plan_digest"]:
            raise GateError("Recovery plan approval does not match this candidate context")
    body = (
        "Created by **SDLC Studio's live workflow**, not a simulation.\n\n"
        f"Run: `{request['run_id']}`\n\nCandidate: `{request['candidate']}`\n\n"
        f"Base: `{context['base']['sha']}`\n\nApproved plan: `{request['plan_digest']}`\n\n"
        "## Requirement\n"
        + context["requirement"]
        + "\n\n## Acceptance criteria\n"
        + "\n".join("- " + c for c in context["criteria"])
        + "\n\n## Verification\n"
        + "\n".join(
            f"- {e['kind']}: {e['status']}" + (f" ({e['tests']} tests)" if e.get("tests") is not None else "")
            for e in request["evidence"]
        )
        + "\n\nIndependent agent calls are advisory reviews, not human GitHub approvals. "
        "GitHub CI and human review are still required. No automatic merge or deployment. "
        "Container reports are for this cooperative pilot, not hardened hostile-code attestation."
    )
    with GitHub() as gh:
        if context.get("recovery"):
            from ..prs.recovery import publish

            return publish(gh, context, request["candidate"])
        return gh.publish(context, request["candidate"], request["run_id"], request["title"], body)


@guarded
def live_merge_capability(request):
    from .merge import capability

    return capability()


@guarded
def live_merge_check(request):
    from .merge import check_merge

    return check_merge(request)


@guarded
def live_merge_execute(request):
    from .merge import execute_merge

    return execute_merge(request)

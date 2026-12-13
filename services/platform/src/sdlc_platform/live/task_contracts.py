"""Versioned trusted contracts; unknown requirements use independent generated tests."""

from ..domain import digest
from .policy import GateError

CREATE_TASK = "create-task-v1"
GENERIC = "python-feature-v1"
NODE_GENERIC = "node-feature-v1"
CREATE_TASK_CRITERIA = [
    "Accept exactly one string title, trim outer whitespace, preserve internal whitespace, and require 1–120 Unicode code points",
    "Return HTTP 201 with a unique UUID id, normalized title, and status todo; duplicate titles are allowed and each request creates a distinct task",
    "Reject missing, null, non-string, blank, over-limit titles and unknown fields with HTTP 422 without creating tasks; validate input before checking capacity",
    "No Location header is required, and JSON field order is not part of the response contract",
    "Use single-process in-memory storage isolated per test; document that restarting loses all tasks",
    "Allow at most 1,000 stored tasks per application instance: a valid request at capacity returns HTTP 503 without creating or replacing a task; concurrent requests must not exceed the limit",
    "Preserve all existing health checks; add success, invalid-input, Unicode boundary, duplicate-title, storage-isolation, capacity-boundary, and no-mutation-on-rejection tests",
    "Document the request, response, validation and capacity errors in OpenAPI and add a README request example and the in-memory limitations",
]


def select_contract(criteria, repository=None):
    from ..repositories.models import PILOT

    if repository is not None and repository != PILOT:
        return GENERIC
    # Exact criteria matching prevents applying a feature oracle by keyword similarity.
    return CREATE_TASK if criteria == CREATE_TASK_CRITERIA else GENERIC


def contract_for(context):
    # Histories written before contracts were explicit retain their original checks.
    from ..stacks import STACK_REGISTRY

    value = context.get("task_contract", CREATE_TASK)
    allowed_contracts = {CREATE_TASK, *(spec.default_task_contract for spec in STACK_REGISTRY.values())}
    if value not in allowed_contracts:
        raise GateError("Unknown task verification contract; start a new approved run")
    return value


def approval_payload(context, discussion=True):
    keys = ["requirement", "criteria", "base", "plan", "profile", "image", "model_config"]
    if "retrieval_enabled" in context:
        keys.append("retrieval_enabled")
    if "recovery" in context:
        keys.append("recovery")
    if "external_ticket" in context:
        keys.append("external_ticket")
    if discussion:
        keys.append("discussion")
    if "criterion_policy" in context:
        keys.append("criterion_policy")
    if "task_contract" in context:
        keys.append("task_contract")
    if "merge_policy" in context:
        keys.append("merge_policy")
    return {key: context.get(key) for key in keys}


def approval_digest(context, discussion=True):
    return digest(approval_payload(context, discussion))

"""Opt-in, fail-safe LangSmith tracing, secret scrubbing, and closed-loop feedback."""

from __future__ import annotations

import hashlib
import os
import re
from collections import OrderedDict
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlparse
from uuid import NAMESPACE_URL, UUID, uuid5

from langsmith import Client
from langsmith.run_trees import RunTree
from langsmith.utils import LangSmithConflictError

from . import diagnostics

_TRUTHY = {"1", "true", "yes", "on"}
_VALID_MODES = {"scrubbed", "metadata_only", "off"}
_TERMINAL_STATES = {"pr_opened", "merged", "merge_unconfirmed", "needs_attention", "cancelled", "expired"}
_SENSITIVE_KEY_RE = re.compile(
    r"(?:api[_-]?key|token|secret|password|authorization|cookie|private[_-]?key|credential)",
    re.IGNORECASE,
)
_SECRET_PATTERNS = (
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"sk-(?:proj-|svcacct-)?[A-Za-z0-9_-]{12,}"),
    re.compile(r"sk-ant-[A-Za-z0-9_-]{12,}"),
    re.compile(r"AIza[0-9A-Za-z_-]{35}"),
    re.compile(r"(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{12,}"),
    re.compile(r"github_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"lsv2_(?:pt|sk)_[A-Za-z0-9_]{12,}"),
    re.compile(r"Bearer\s+[A-Za-z0-9._~+/=-]{8,}"),
    re.compile(r"(?:postgres(?:ql)?|https?)://[^:\s/@]+:[^@\s/]+@"),
)
_ENV_SECRET_NAMES = (
    "LIVE_GITHUB_TOKEN",
    "LIVE_OPENAI_API_KEY",
    "LIVE_ANTHROPIC_API_KEY",
    "LIVE_GEMINI_API_KEY",
    "LIVE_OPENAI_COMPATIBLE_API_KEY",
    "LIVE_MODEL_API_KEY",
    "LANGSMITH_API_KEY",
    "SDLC_OPERATOR_TOKEN",
)
_METADATA_ONLY_REDACT_KEYS = {
    "system",
    "user",
    "prompt",
    "source",
    "files",
    "baseline_source",
    "content",
    "output",
    "requirement",
    "owner_message",
    "repository_context",
}
_SAFE_URL_RE = re.compile(r"^https://[A-Za-z0-9.-]+(?::\d+)?/[^\s<>'\"]+$")

_active_span: ContextVar[RunTree | None] = ContextVar("sdlc_langsmith_span", default=None)
_client_cache: tuple[tuple[str, str], Client] | None = None
_root_dotted_orders: dict[str, str] = {}


def trace_mode() -> str:
    mode = os.environ.get("SDLC_TRACE_MODE", "scrubbed").strip().lower()
    return mode if mode in _VALID_MODES else "off"


def enabled() -> bool:
    flag = os.environ.get("LANGSMITH_TRACING", "").strip().lower() in _TRUTHY
    key = bool(os.environ.get("LANGSMITH_API_KEY", "").strip())
    return flag and trace_mode() != "off" and key


def project_name() -> str:
    return os.environ.get("LANGSMITH_PROJECT", "agentic-sdlc-platform").strip() or "agentic-sdlc-platform"


def status_summary() -> dict[str, Any]:
    active = enabled()
    return {
        "enabled": active,
        "mode": trace_mode() if active else "off",
        "project": project_name() if active else None,
    }


def root_run_id(run_id: str) -> UUID:
    raw = bytearray(hashlib.sha256(f"sdlc-studio:run:{run_id}".encode()).digest()[:16])
    raw[6] = (raw[6] & 0x0F) | 0x70
    raw[8] = (raw[8] & 0x3F) | 0x80
    return UUID(bytes=bytes(raw))


def feedback_id(run_id: str, key: str) -> UUID:
    return uuid5(NAMESPACE_URL, f"sdlc-studio:feedback:{run_id}:{key}")


def safe_trace_url(url: str | None) -> str | None:
    if not isinstance(url, str):
        return None
    candidate = url.strip()
    if not _SAFE_URL_RE.fullmatch(candidate):
        return None
    parsed = urlparse(candidate)
    if parsed.scheme != "https" or not parsed.netloc or "@" in parsed.netloc:
        return None
    return candidate


def _scrub_string(text: str, max_str: int) -> str:
    from . import models

    result = text
    for env_name in _ENV_SECRET_NAMES:
        secret = os.environ.get(env_name, "")
        if len(secret) >= 6 and secret in result:
            result = result.replace(secret, "[REDACTED]")
    for secret in models.all_provider_secret_values():
        if len(secret) >= 6 and secret in result:
            result = result.replace(secret, "[REDACTED]")
    for pattern in _SECRET_PATTERNS:
        result = pattern.sub("[REDACTED]", result)
    if len(result) > max_str:
        return result[:max_str] + "... [truncated]"
    return result


def redact_payload(value: Any) -> dict[str, Any]:
    if isinstance(value, str):
        size = len(value.encode("utf-8", errors="replace"))
        return {"redacted": True, "mode": "metadata_only", "bytes": size}
    if isinstance(value, (dict, list)):
        size = len(str(value).encode("utf-8", errors="replace"))
        return {"redacted": True, "mode": "metadata_only", "bytes": size, "keys": len(value)}
    return {"redacted": True, "mode": "metadata_only", "bytes": 0}


def scrub(value: Any, *, mode: str = "scrubbed", max_str: int = 65536) -> Any:
    if isinstance(value, str):
        return _scrub_string(value, max_str)
    if isinstance(value, dict):
        cleaned: dict[str, Any] = {}
        for k, v in value.items():
            key = str(k)
            if _SENSITIVE_KEY_RE.search(key):
                cleaned[key] = "[REDACTED]"
            elif mode == "metadata_only" and key in _METADATA_ONLY_REDACT_KEYS:
                cleaned[key] = redact_payload(v)
            else:
                cleaned[key] = scrub(v, mode=mode, max_str=max_str)
        return cleaned
    if isinstance(value, list):
        return [scrub(item, mode=mode, max_str=max_str) for item in value]
    if isinstance(value, tuple):
        return [scrub(item, mode=mode, max_str=max_str) for item in value]
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return _scrub_string(str(value), max_str)


# Temporal can persist a terminal snapshot once for the state transition and
# again when all update handlers finish. Only cache successful trace writes.
_completed_exports: OrderedDict[tuple, tuple[str, ...]] = OrderedDict()


def reset_client() -> None:
    global _client_cache
    _client_cache = None
    _root_dotted_orders.clear()
    _completed_exports.clear()


def _get_client() -> Client | None:
    global _client_cache
    if not enabled():
        return None
    key = os.environ.get("LANGSMITH_API_KEY", "").strip()
    endpoint = os.environ.get("LANGSMITH_ENDPOINT", "").strip()
    cache_key = (key, endpoint)
    if _client_cache and _client_cache[0] == cache_key:
        return _client_cache[1]
    kwargs: dict[str, Any] = {"api_key": key}
    if endpoint:
        kwargs["api_url"] = endpoint
    client = Client(**kwargs)
    _client_cache = (cache_key, client)
    return client


def _emit_failure(exc: Exception) -> None:
    diagnostics.emit("langsmith_trace_failed", exception_type=type(exc).__name__)


def _persist_trace_record(
    run_id: str,
    trace_id: str,
    project: str,
    url: str | None,
    mode: str,
    dotted_order: str | None = None,
) -> None:
    try:
        if not os.environ.get("DATABASE_URL"):
            return
        from ..storage import save_run_trace

        save_run_trace(run_id, trace_id, project, url, mode, dotted_order)
    except Exception as exc:  # noqa: BLE001 -- tracing storage must never block or retry model work
        _emit_failure(exc)


def _resolve_root_dotted_order(run_id: str) -> str | None:
    cached = _root_dotted_orders.get(run_id)
    if cached:
        return cached
    try:
        if not os.environ.get("DATABASE_URL"):
            return None
        from ..storage import get_run_trace_dotted_order

        loaded = get_run_trace_dotted_order(run_id)
    except Exception as exc:  # noqa: BLE001 -- tracing storage fallback must never fail execution
        _emit_failure(exc)
        return None
    if loaded:
        _root_dotted_orders[run_id] = loaded
    return loaded


class SpanHandle:
    """Fail-safe handle exposed inside tracing context managers."""

    def __init__(self, tree: RunTree | None, mode: str) -> None:
        self._tree = tree
        self._mode = mode
        self._outputs: dict[str, Any] = {}
        self._error: str | None = None

    def set_outputs(self, outputs: dict[str, Any]) -> None:
        self._outputs.update(scrub(outputs, mode=self._mode))

    def set_error(self, error: str) -> None:
        self._error = _scrub_string(error, 2000)

    def record_response(
        self,
        data: dict[str, Any],
        usage: dict[str, Any] | None,
        response_id: str | None = None,
        resolved_model: str | None = None,
    ) -> None:
        raw_usage = usage or {}
        usage_meta = {
            k: raw_usage[k]
            for k in ("input_tokens", "output_tokens", "total_tokens")
            if isinstance(raw_usage.get(k), int)
        }
        payload: dict[str, Any] = {
            "output": data,
            "response_id": response_id,
            "model": resolved_model,
        }
        if usage_meta:
            payload["usage_metadata"] = usage_meta
        self._outputs.update(scrub(payload, mode=self._mode))
        if self._tree is not None and usage_meta:
            extra = dict(self._tree.extra or {})
            meta = dict(extra.get("metadata") or {})
            meta["usage_metadata"] = usage_meta
            extra["metadata"] = meta
            self._tree.extra = extra


def ensure_root_run(
    run_id: str,
    *,
    repository: str | None = None,
    title: str | None = None,
    mode: str = "live",
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    client = _get_client()
    if client is None:
        return None
    current_mode = trace_mode()
    project = project_name()
    rid = root_run_id(run_id)
    try:
        tags = [f"mode:{mode}", f"trace_mode:{current_mode}"]
        if repository:
            tags.append(f"repo:{repository}")
        tree = RunTree(
            id=rid,
            name="sdlc_live_run" if mode == "live" else f"sdlc_{mode}_run",
            run_type="chain",
            session_name=project,
            inputs=scrub({"run_id": run_id, "repository": repository, "title": title}, mode=current_mode),
            tags=tags,
            extra={"metadata": scrub(metadata or {}, mode=current_mode)},
            ls_client=client,
        )
        tree.post()
        _root_dotted_orders[run_id] = tree.dotted_order
        url: str | None = None
        try:
            url = safe_trace_url(tree.get_url())
        except Exception:  # noqa: BLE001 -- URL resolution is optional convenience metadata
            url = None
        _persist_trace_record(run_id, str(rid), project, url, current_mode, tree.dotted_order)
        return {"trace_id": str(rid), "project": project, "trace_url": url, "trace_mode": current_mode}
    except Exception as exc:  # noqa: BLE001 -- telemetry must never block execution
        _emit_failure(exc)
        return None


@contextmanager
def activity_span(
    run_id: str,
    activity_name: str,
    *,
    attempt: int = 1,
    repository: str | None = None,
    inputs: dict[str, Any] | None = None,
):
    client = _get_client()
    if client is None:
        yield SpanHandle(None, "off")
        return
    current_mode = trace_mode()
    project = project_name()
    rid = root_run_id(run_id)
    tree: RunTree | None = None
    handle = SpanHandle(None, current_mode)
    token = None
    try:
        tags = [f"activity:{activity_name}", f"attempt:{attempt}"]
        if repository:
            tags.append(f"repo:{repository}")
        order = _resolve_root_dotted_order(run_id)
        # Early activities (e.g. epic planning) need a standalone trace without a root.
        parent = {"trace_id": rid, "parent_run_id": rid, "parent_dotted_order": order} if order else {}
        tree = RunTree(
            name=activity_name,
            run_type="chain",
            **parent,
            session_name=project,
            inputs=scrub(inputs or {}, mode=current_mode),
            tags=tags,
            extra={"metadata": {"run_id": run_id, "attempt": attempt, "repository": repository}},
            ls_client=client,
        )
        handle = SpanHandle(tree, current_mode)
        tree.post()
        token = _active_span.set(tree)
    except Exception as exc:  # noqa: BLE001
        _emit_failure(exc)
        tree = None
        handle = SpanHandle(None, current_mode)
    try:
        yield handle
    except Exception as exc:
        handle.set_error(type(exc).__name__)
        raise
    finally:
        if token is not None:
            _active_span.reset(token)
        if tree is not None:
            try:
                tree.end(outputs=handle._outputs or None, error=handle._error)
                tree.patch()
            except Exception as exc:  # noqa: BLE001
                _emit_failure(exc)


@contextmanager
def llm_span(
    role: str,
    provider: str,
    model: str,
    system: str,
    user: str,
    *,
    prompt_version: str | None = None,
    reasoning_effort: str | None = None,
):
    client = _get_client()
    if client is None:
        yield SpanHandle(None, "off")
        return
    current_mode = trace_mode()
    project = project_name()
    parent = _active_span.get()
    tree: RunTree | None = None
    handle = SpanHandle(None, current_mode)
    try:
        inputs = scrub({"system": system, "user": user}, mode=current_mode)
        meta: dict[str, Any] = {
            "ls_provider": provider,
            "ls_model_name": model,
            "role": role,
            "prompt_version": prompt_version,
        }
        if reasoning_effort:
            meta["reasoning_effort"] = reasoning_effort
        kwargs: dict[str, Any] = {
            "name": f"llm:{role}",
            "run_type": "llm",
            "inputs": inputs,
            "tags": [f"role:{role}", f"provider:{provider}", f"model:{model}"],
            "extra": {"metadata": meta},
        }
        if parent is not None:
            tree = parent.create_child(**kwargs)
        else:
            tree = RunTree(**kwargs, session_name=project, ls_client=client)
        handle = SpanHandle(tree, current_mode)
        tree.post()
    except Exception as exc:  # noqa: BLE001
        _emit_failure(exc)
        tree = None
        handle = SpanHandle(None, current_mode)
    try:
        yield handle
    except Exception as exc:
        handle.set_error(type(exc).__name__)
        raise
    finally:
        if tree is not None:
            try:
                tree.end(outputs=handle._outputs or None, error=handle._error)
                tree.patch()
            except Exception as exc:  # noqa: BLE001
                _emit_failure(exc)


@contextmanager
def sandbox_span(stage: str, file_count: int, *, stack_adapter: str | None = None):
    client = _get_client()
    if client is None:
        yield SpanHandle(None, "off")
        return
    current_mode = trace_mode()
    project = project_name()
    parent = _active_span.get()
    tree: RunTree | None = None
    handle = SpanHandle(None, current_mode)
    try:
        kwargs: dict[str, Any] = {
            "name": f"sandbox:{stage}",
            "run_type": "tool",
            "inputs": {"stage": stage, "file_count": file_count, "stack_adapter": stack_adapter},
            "tags": [f"sandbox:{stage}"],
        }
        if parent is not None:
            tree = parent.create_child(**kwargs)
        else:
            tree = RunTree(**kwargs, session_name=project, ls_client=client)
        handle = SpanHandle(tree, current_mode)
        tree.post()
    except Exception as exc:  # noqa: BLE001
        _emit_failure(exc)
        tree = None
        handle = SpanHandle(None, current_mode)
    try:
        yield handle
    except Exception as exc:
        handle.set_error(type(exc).__name__)
        raise
    finally:
        if tree is not None:
            try:
                tree.end(outputs=handle._outputs or None, error=handle._error)
                tree.patch()
            except Exception as exc:  # noqa: BLE001
                _emit_failure(exc)


def _create_feedback(
    client: Client,
    run_id: str,
    key: str,
    score: float,
    *,
    comment: str | None = None,
) -> None:
    rid = root_run_id(run_id)
    try:
        client.create_feedback(
            run_id=rid,
            trace_id=rid,
            key=key,
            score=score,
            comment=comment,
            feedback_id=feedback_id(run_id, key),
        )
    except LangSmithConflictError:
        # Persist replays approval feedback with the same deterministic ID.
        # Do not let a duplicate prevent terminal metrics and trace closure.
        return


def sync_snapshot_feedback(snapshot: dict[str, Any]) -> list[str]:
    client = _get_client()
    if client is None or snapshot.get("mode") != "live":
        return []
    run_id = snapshot["id"]
    state = snapshot.get("state")
    export_key = (run_id, state, snapshot.get("revision"), project_name())
    exported = _completed_exports.get(export_key)
    if exported is not None:
        return list(exported)
    emitted: list[str] = []
    try:
        approval = snapshot.get("plan_approval")
        if approval:
            if approval.get("mode") == "auto_when_clear":
                _create_feedback(
                    client,
                    run_id,
                    "plan_auto_approved",
                    1.0,
                    comment="Plan auto-approved by policy (0 blocking questions)",
                )
                emitted.append("plan_auto_approved")
            else:
                _create_feedback(
                    client,
                    run_id,
                    "human_plan_approved",
                    1.0,
                    comment="Plan approved by operator",
                )
                emitted.append("human_plan_approved")
        if state not in _TERMINAL_STATES:
            return emitted

        rid = root_run_id(run_id)
        terminal_error = (
            (snapshot.get("events") or [{}])[-1].get("message")
            if state in {"needs_attention", "cancelled", "expired"}
            else None
        )
        client.update_run(
            rid,
            end_time=datetime.now(UTC),
            outputs=scrub(
                {
                    "state": state,
                    "pr": snapshot.get("pr"),
                    "candidate": snapshot.get("candidate"),
                    "cycle": snapshot.get("cycle", 0),
                },
                mode=trace_mode(),
            ),
            error=_scrub_string(terminal_error, 2000) if terminal_error else None,
        )

        if not snapshot.get("plan_approval") and state in {"cancelled", "expired"}:
            _create_feedback(
                client,
                run_id,
                "human_plan_approved",
                0.0,
                comment=f"Run ended in {state} before approval",
            )
            emitted.append("human_plan_approved")

        evidence = snapshot.get("evidence") or []
        by_kind = {item.get("kind"): item for item in evidence if isinstance(item, dict)}

        test_kinds = ("lint", "unit_tests", "regression_tests")
        if all(k in by_kind for k in test_kinds):
            tests_passed = all(by_kind[k].get("status") == "passed" for k in test_kinds)
            _create_feedback(
                client,
                run_id,
                "sandbox_tests_passed",
                1.0 if tests_passed else 0.0,
            )
            emitted.append("sandbox_tests_passed")
            first_pass = tests_passed and snapshot.get("cycle", 0) == 0
            _create_feedback(
                client,
                run_id,
                "first_pass_verified",
                1.0 if first_pass else 0.0,
            )
            emitted.append("first_pass_verified")

        for review_kind, fb_key in (
            ("code_review", "code_review_passed"),
            ("security_review", "security_review_passed"),
        ):
            if review_kind in by_kind:
                item = by_kind[review_kind]
                passed = item.get("status") == "passed" and not item.get("findings")
                findings = len(item.get("findings") or [])
                _create_feedback(
                    client,
                    run_id,
                    fb_key,
                    1.0 if passed else 0.0,
                    comment=f"status={item.get('status')}, findings={findings}",
                )
                emitted.append(fb_key)

        _create_feedback(client, run_id, "repair_cycles_used", float(snapshot.get("cycle", 0)))
        emitted.append("repair_cycles_used")

        _create_feedback(
            client,
            run_id,
            "pr_published",
            1.0 if snapshot.get("pr") else 0.0,
        )
        emitted.append("pr_published")
        if snapshot.get("revision") is not None:
            _completed_exports[export_key] = tuple(emitted)
            if len(_completed_exports) > 512:
                _completed_exports.popitem(last=False)
        return emitted
    except Exception as exc:  # noqa: BLE001 -- feedback errors must never abort persistence
        _emit_failure(exc)
        return emitted


def record_pr_feedback(run_id: str, observation: dict[str, Any]) -> str | None:
    client = _get_client()
    if client is None:
        return None
    pr_state = observation.get("state")
    if pr_state not in {"pr_merged", "pr_closed_unmerged"}:
        return None
    try:
        merged = pr_state == "pr_merged"
        comment = (
            f"merge_commit_sha={observation.get('merge_commit_sha')}"
            if merged and observation.get("merge_commit_sha")
            else pr_state
        )
        _create_feedback(client, run_id, "pr_merged", 1.0 if merged else 0.0, comment=comment)
        return "pr_merged"
    except Exception as exc:  # noqa: BLE001
        _emit_failure(exc)
        return None

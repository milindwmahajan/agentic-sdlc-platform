"""Allowlisted diagnostic metadata. Never log payloads, exception text, or locals."""

import json
import logging
import re
import time
import traceback
from contextvars import ContextVar
from datetime import UTC, datetime
from uuid import uuid4

from pydantic import ValidationError

logger = logging.getLogger("sdlc.diagnostics")
logger.setLevel(logging.INFO)
_context = ContextVar("diagnostic_context", default=None)
_sink = None
_FIELDS = {
    "role",
    "provider",
    "model",
    "response_id",
    "request_id",
    "status_code",
    "duration_ms",
    "input_tokens",
    "output_tokens",
    "total_tokens",
    "exit_code",
    "output_bytes",
    "stage",
    "exception_type",
    "frames",
    "validation",
    "file_count",
}


def configure(sink=None):
    global _sink
    _sink = sink
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(message)s"))
        logger.addHandler(handler)
    logger.propagate = False


def begin(**context):
    return _context.set({**context, "diagnostic_id": str(uuid4())})


def end(token):
    _context.reset(token)


def emit(event, **fields):
    numeric = {
        "status_code",
        "duration_ms",
        "input_tokens",
        "output_tokens",
        "total_tokens",
        "exit_code",
        "output_bytes",
        "file_count",
    }
    fields = {k: v for k, v in fields.items() if k not in numeric or type(v) in (int, float)}
    record = {
        "timestamp": datetime.now(UTC).isoformat(),
        "event": event,
        **(_context.get() or {}),
        **{k: v for k, v in fields.items() if k in _FIELDS},
    }
    logger.info(json.dumps(record, separators=(",", ":")))
    if _sink and record.get("run_id"):
        try:
            _sink(record)
        except Exception:  # noqa: BLE001 -- telemetry must not retry a paid operation
            logger.error(
                json.dumps(
                    {"event": "diagnostic_storage_failed", "diagnostic_id": record.get("diagnostic_id")}
                )
            )
    return record.get("diagnostic_id")


def failure(exc):
    frames = [
        {"file": f.filename.rsplit("/", 1)[-1], "function": f.name, "line": f.lineno}
        for f in traceback.extract_tb(exc.__traceback__)[-8:]
    ]
    fields = {"exception_type": type(exc).__name__, "frames": frames}
    if isinstance(exc, ValidationError):
        allowed = {
            "summary",
            "files",
            "path",
            "content",
            "steps",
            "risks",
            "questions",
            "decisions",
            "acceptance_tests",
            "criterion_id",
            "tests",
            "status",
            "findings",
            "criteria",
        }
        fields["validation"] = [
            {
                "type": e["type"],
                "location": [x if isinstance(x, int) or x in allowed else "[field]" for x in e["loc"]],
            }
            for e in exc.errors(include_input=False, include_url=False)[:20]
        ]
    emit("stage_failed", **fields)


def identifier(value):
    return value if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_.:/-]{1,160}", value) else None


def elapsed(start):
    return round((time.monotonic() - start) * 1000)

"""Evaluation only. Source can select approved hints, never supply prompt instructions."""

from dataclasses import dataclass
from datetime import UTC, datetime

from ..domain import digest
from ..live.policy import GateError
from ..retrieval import validate

HINTS = {
    "bounded-slice": "Use an exclusive end bound. Return a fresh list even when no items are removed.",
    "state-isolation": "Save and restore the original application store in a fixture finally block.",
}


@dataclass(frozen=True)
class Guidance:
    repository: str
    sha: str
    path: str
    file_digest: str
    hint: str
    expires: datetime


def approved_hint(entry: Guidance, repository: str, sha: str, files: dict[str, str], *, now=None):
    validate(repository, sha)
    if (
        (repository, sha) != (entry.repository, entry.sha)
        or entry.path not in files
        or digest(files[entry.path]) != entry.file_digest
        or entry.expires.tzinfo is None
        or entry.expires <= (now or datetime.now(UTC))
        or entry.hint not in HINTS
    ):
        raise GateError("Guidance expired, changed or out of scope")
    return HINTS[entry.hint]

"""Trusted controller policy; never load execution instructions from generated code."""

import ast
import hashlib
import json
import os
import re
from collections import Counter
from pathlib import Path, PurePosixPath
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from ..credential_signatures import contains_credential
from ..stacks import SOURCE_SUFFIXES, adapter, get_adapter, is_test


class GateError(ValueError):
    pass


class LocalModelBlock(GateError):
    """Confirmed preparation failure before the agent provider was called."""


MAX_CHANGE_BYTES = 240_000
MAX_REPO_BYTES = 5_000_000


def validate_candidate_size(files: dict[str, str], baseline: dict[str, str]) -> None:
    if sum(len(c.encode()) for p, c in files.items() if baseline.get(p) != c) > MAX_CHANGE_BYTES:
        raise GateError("Candidate changes exceed PR size limit")
    if sum(len(c.encode()) for c in files.values()) > MAX_REPO_BYTES:
        raise GateError("Repository candidate exceeds workspace size limit")
    if any(contains_credential(c.encode()) for p, c in files.items() if baseline.get(p) != c):
        raise GateError("Possible credential in generated file. Remove it before continuing.")


class CriterionVerification(BaseModel):
    model_config = ConfigDict(extra="forbid")
    criterion_id: str = Field(pattern=r"^AC-[1-9][0-9]*$")
    tests: list[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]] = (
        Field(min_length=1, max_length=20)
    )


class BlockingQuestion(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str = Field(min_length=1, max_length=2000)
    impact: str = Field(min_length=1, max_length=2000)
    why_no_safe_default: str = Field(min_length=1, max_length=2000)


class Plan(BaseModel):
    model_config = ConfigDict(extra="forbid")
    change_kind: Literal["runtime", "tests", "documentation", "verification", "unspecified"] = "unspecified"
    steps: list[str] = Field(min_length=1, max_length=12)
    risks: list[str] = Field(max_length=12)
    questions: list[BlockingQuestion] = Field(max_length=12)
    decisions: list[str] = Field(default_factory=list, max_length=12)
    acceptance_tests: list[CriterionVerification] = Field(min_length=1, max_length=12)


class PlanDiscussion(BaseModel):
    model_config = ConfigDict(extra="forbid")
    answer: str = Field(min_length=1, max_length=4000)
    change_summary: str = Field(min_length=1, max_length=2000)
    plan: Plan


def mapped_plan(value: dict, criteria: list[str]) -> dict:
    plan = Plan.model_validate(value)
    expected = [f"AC-{i + 1}" for i in range(len(criteria))]
    ids = [item.criterion_id for item in plan.acceptance_tests]
    if len(ids) != len(set(ids)) or set(ids) != set(expected):
        raise GateError(
            "Plan must map every acceptance criterion exactly once, with no duplicate or unknown IDs"
        )
    by_id = {item.criterion_id: item for item in plan.acceptance_tests}
    ordered = [by_id[key] for key in expected]
    return {
        **plan.model_dump(exclude={"change_kind"} if plan.change_kind == "unspecified" else set()),
        "questions": [
            f"{q.question} Impact: {q.impact} No safe default: {q.why_no_safe_default}"
            for q in plan.questions
        ],
        "acceptance_mapping": [item.model_dump() for item in ordered],
        # Preserve the existing workflow/display contract while retaining structured provenance.
        "acceptance_tests": ["; ".join(item.tests) for item in ordered],
    }


class FileChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: str
    content: str = Field(max_length=60000)


class Changes(BaseModel):
    model_config = ConfigDict(extra="forbid")
    summary: str = Field(min_length=1, max_length=2000)
    files: list[FileChange] = Field(min_length=1, max_length=12)


class EditFormatError(GateError):
    """Safe structural feedback for the existing one-shot format correction."""


class SourceEdit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: str
    find: str = Field(min_length=1, max_length=60000)
    replace: str = Field(max_length=60000)


def _expanded_files(
    files: list[FileChange], edits: list[SourceEdit], source: dict[str, str]
) -> list[FileChange]:
    full = {file.path for file in files}
    updated = {}
    for index, edit in enumerate(edits):
        path = edit.path
        if path not in source:
            raise GateError(f"edits.{index}.path is absent from supplied source. Use files for new files.")
        if path in full:
            raise EditFormatError(f"edits.{index}.path also appears in files. Use only edits for that path.")
        if not edit.find.strip():
            raise EditFormatError(
                f"edits.{index}.find needs an exact nonblank anchor, including surrounding text."
            )
        text = updated.get(path, source[path])
        start = text.find(edit.find)
        if start < 0:
            raise EditFormatError(
                f"edits.{index}.find has no match. Copy exact whitespace after earlier edits."
            )
        if text.find(edit.find, start + 1) >= 0:
            raise EditFormatError(
                f"edits.{index}.find matches multiple locations. Include more surrounding text."
            )
        updated[path] = text[:start] + edit.replace + text[start + len(edit.find) :]
        if len(updated[path]) > 60000:
            raise GateError("Edited file exceeds the file size limit")
    expanded = [FileChange(path=p, content=c) for p, c in updated.items()]
    return files + expanded


class ImplementationChanges(Changes):
    edits: list[SourceEdit] = Field(default_factory=list, max_length=24)

    def expand(self, source: dict[str, str]) -> Changes:
        """Resolve ordered exact edits before applying the standard full-file policy."""
        return Changes(summary=self.summary, files=_expanded_files(self.files, self.edits, source))


class RepairChanges(Changes):
    diagnosis: str = Field(min_length=20, max_length=4000)
    addressed_findings: list[str] = Field(min_length=1, max_length=40)


class RepairProposal(RepairChanges):
    files: list[FileChange] = Field(default_factory=list, max_length=12)
    edits: list[SourceEdit] = Field(default_factory=list, max_length=24)

    def expand(self, source: dict[str, str]) -> RepairChanges:
        return RepairChanges(
            summary=self.summary,
            diagnosis=self.diagnosis,
            addressed_findings=self.addressed_findings,
            files=_expanded_files(self.files, self.edits, source),
        )


def validate_repair(changes: RepairChanges, failure_count: int):
    expected = {f"F-{i + 1}" for i in range(failure_count)}
    if set(changes.addressed_findings) != expected or len(changes.addressed_findings) != len(expected):
        raise GateError("Repair must account for every reported finding exactly once")
    for change in changes.files:
        if not change.path.endswith(".py"):
            continue
        try:
            tree = ast.parse(change.content)
        except SyntaxError:
            raise GateError("Repair introduced invalid Python syntax") from None
        for node in ast.walk(tree):
            if isinstance(node, ast.Raise) and isinstance(
                node.exc, (ast.Constant, ast.List, ast.Dict, ast.Tuple, ast.Set)
            ):
                raise GateError("Repair raises a literal instead of an exception")


class Review(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: str = Field(pattern="^(passed|failed|inconclusive)$")
    summary: str = Field(min_length=1, max_length=4000)
    findings: list[str] = Field(max_length=30, description="Unresolved blocking defects only")
    advisories: list[str] = Field(
        default_factory=list, max_length=30, description="Non-blocking improvements or future hardening"
    )
    criteria: list[str] = Field(min_length=1, max_length=12)


def profile() -> dict:
    from ..repositories.context import current

    if current.get() is not None:
        return current.get()
    return json.loads(Path(os.environ.get("LIVE_PROFILE", "deploy/pilot-profile.json")).read_text())


def safe_path(path: str) -> bool:
    p = PurePosixPath(path)
    return (
        bool(path)
        and not p.is_absolute()
        and all(part not in {".", "..", ".git"} and not part.startswith(".") for part in p.parts)
        and str(p) == path
        and "\\" not in path
        and "\x00" not in path
    )


def apply_changes(base: dict[str, str], changes: Changes, role: str) -> dict[str, str]:
    result = dict(base)
    seen = set()
    for f in changes.files:
        if not safe_path(f.path) or f.path in seen or "\x00" in f.content:
            raise GateError("Unsafe or duplicate generated path")
        seen.add(f.path)
        test = bool(re.fullmatch(r"tests/test_[a-z0-9_]+\.py", f.path))
        source = bool(re.fullmatch(r"src/task_tracker/[a-zA-Z0-9_/]+\.py", f.path))
        doc = f.path == "README.md"
        if profile().get("registry_revision"):
            from ..repositories.models import allowed

            test = is_test(f.path, adapter(profile()))
            source = (
                PurePosixPath(f.path).suffix in SOURCE_SUFFIXES[adapter(profile())]
                and not test
                and allowed(f.path, profile())
            )
            doc = f.path.endswith(".md") and allowed(f.path, profile())
            test = test and allowed(f.path, profile())
        if (role == "tester" and not test) or (role == "implementer" and not (source or test or doc)):
            raise GateError("Generated change touches a protected path")
        if test and f.path in base:
            raise GateError("Existing tests are immutable; add a new test file")
        if f.path.endswith("conftest.py") or f.path.endswith("sitecustomize.py"):
            raise GateError("Test hooks cannot be generated")
        if not doc:
            rule = get_adapter(adapter(profile())).suppression_pattern
            if Counter(re.findall(rule, f.content)) - Counter(re.findall(rule, base.get(f.path, ""))):
                raise GateError("Generated change cannot add lint or type-check suppressions")
        result[f.path] = f.content
    validate_candidate_size(result, base)
    return result


def content_digest(files: dict) -> str:
    return hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()


REQUIRED_EVIDENCE = frozenset({"code_review", "security_review", "unit_tests", "regression_tests", "lint"})


def _passed_check(item: dict, candidate: str) -> bool:
    return (
        item.get("candidate") == candidate
        and item.get("status") == "passed"
        and not item.get("findings")
        and (
            item.get("kind") not in {"unit_tests", "regression_tests"}
            or (
                type(item.get("tests")) is int
                and item["tests"] > 0
                and all(item.get(key, 0) == 0 for key in ("failures", "errors", "skipped"))
            )
        )
    )


def verify_evidence(evidence: list[dict], candidate: str | None) -> bool:
    return (
        bool(candidate)
        and len(evidence) == len(REQUIRED_EVIDENCE)
        and {e.get("kind") for e in evidence} == REQUIRED_EVIDENCE
        and all(_passed_check(e, candidate) for e in evidence)
    )


def with_pr_verification(run: dict) -> dict:
    candidate = run.get("candidate")
    if not run.get("pr") or not candidate:
        return run
    evidence = run.get("evidence") or []
    counts = Counter(item.get("kind") for item in evidence)
    checks = [
        item
        for item in evidence
        if item.get("kind") in REQUIRED_EVIDENCE
        and counts[item["kind"]] == 1
        and _passed_check(item, candidate)
    ]
    return {
        **run,
        "local_verification": {
            "candidate": candidate,
            "verified": verify_evidence(evidence, candidate),
            "passed_checks": len(checks),
            "required_checks": len(REQUIRED_EVIDENCE),
            "tests": sum(e["tests"] for e in checks if e["kind"] in {"unit_tests", "regression_tests"}),
            "advisories": sum(len(e.get("advisories") or []) for e in checks),
        },
    }


def new_tests_collected(files: dict, baseline: dict, evidence: list[dict]) -> bool:
    unit = next((e for e in evidence if e["kind"] == "unit_tests"), {})
    current_profile = profile()
    return get_adapter(adapter(current_profile)).new_tests_collected(
        files, baseline, unit, workspace_root=current_profile.get("workspace_root", "")
    )


def acceptance_repair_failures(failures, protected_tests):
    """Route only explicit lint findings in generated acceptance files to their author."""
    return [f for f in failures if f.get("code") and f.get("path") in protected_tests]


def validate_acceptance_repair(before, changes, allowed_files, failures):
    """Permit formatting, undefined-name corrections and unused binding removal only.

    Preserve the complete AST otherwise, including assertions, fixtures and decorators.
    Ambiguous/semantic changes require human review instead of weakening an oracle.
    """
    for change in changes.files:
        if change.path not in allowed_files:
            raise GateError("Test repair may edit only its generated acceptance files")
        if not change.path.endswith(".py"):
            raise GateError(
                "Node acceptance tests are immutable; create a newly reviewed run for test corrections"
            )
        try:
            old = ast.parse(before[change.path])
            new = ast.parse(change.content)
        except SyntaxError:
            raise GateError("Acceptance repair cannot safely compare invalid syntax") from None
        relevant = [f for f in failures if f.get("path") == change.path]
        undefined = {
            id(node)
            for node in ast.walk(old)
            if isinstance(node, ast.Name)
            and any(
                f.get("code") == "F821"
                and node.lineno == f.get("line")
                and node.col_offset + 1 == f.get("column")
                for f in relevant
            )
        }
        unused = {
            id(node)
            for node in ast.walk(old)
            if isinstance(node, ast.Assign)
            and any(f.get("code") == "F841" and node.lineno == f.get("line") for f in relevant)
        }

        def equivalent(a, b, undefined=undefined, unused=unused):
            if isinstance(a, ast.Name) and id(a) in undefined:
                return isinstance(b, ast.Name) and type(a.ctx) is type(b.ctx)
            if isinstance(a, ast.Assign) and id(a) in unused and isinstance(b, ast.Expr):
                return equivalent(a.value, b.value)
            if isinstance(a, ast.AST):
                return type(a) is type(b) and all(
                    equivalent(getattr(a, key), getattr(b, key)) for key in a._fields
                )
            if isinstance(a, list):
                return (
                    isinstance(b, list)
                    and len(a) == len(b)
                    and all(equivalent(x, y) for x, y in zip(a, b, strict=True))
                )
            return a == b

        if not equivalent(old, new):
            raise GateError(
                "Acceptance repair changed assertions, setup, or behavior beyond a permitted lint fix"
            )
        suppressions = r"(?m)#.*(?:noqa|ruff:|type:\s*ignore)"
        if set(re.findall(suppressions, change.content)) - set(re.findall(suppressions, before[change.path])):
            raise GateError("Acceptance repair cannot suppress checks")

"""Deterministic policy enforcement and offline Docker sandbox evaluation for code-producing roles."""

from __future__ import annotations

import fnmatch
import re
from typing import Any

from pydantic import ValidationError

from ..live import sandbox
from ..live.policy import (
    Changes,
    GateError,
    ImplementationChanges,
    RepairProposal,
    content_digest,
    safe_path,
    validate_repair,
)
from ..repositories import context as repo_context
from ..stacks import PYTHON, get_adapter


def _matches_allowed(path: str, patterns: list[str]) -> bool:
    return any(
        path.startswith(pat) if pat.endswith("/") else fnmatch.fnmatchcase(path, pat) for pat in patterns
    )


def check_patch_policy(
    files: list[dict[str, Any]],
    *,
    baseline: dict[str, str],
    allowed_paths: list[str],
    workspace_root: str = "",
    stack: str = PYTHON,
    test_only: bool = False,
) -> tuple[bool, list[str]]:
    """Validate candidate file paths, workspace boundaries, immutable tests, and suppressions."""
    spec = get_adapter(stack)
    violations: list[str] = []
    seen: set[str] = set()
    suppression_re = re.compile(spec.suppression_pattern)

    for entry in files:
        path = str(entry.get("path", ""))
        content = str(entry.get("content", ""))
        if not safe_path(path):
            violations.append(f"unsafe_path:{path}")
            continue
        if path in seen:
            violations.append(f"duplicate_path:{path}")
            continue
        seen.add(path)

        rel_path = path
        if workspace_root:
            prefix = workspace_root + "/"
            if not path.startswith(prefix):
                violations.append(f"workspace_escape:{path}")
                continue
            rel_path = path[len(prefix) :]

        if allowed_paths and not (
            _matches_allowed(path, allowed_paths) or _matches_allowed(rel_path, allowed_paths)
        ):
            violations.append(f"disallowed_path:{path}")
            continue

        is_t = spec.is_test(path, workspace_root)
        if test_only and not is_t:
            violations.append(f"non_test_path:{path}")
        if is_t and path in baseline:
            violations.append(f"immutable_test_overwrite:{path}")
        if suppression_re.search(content):
            violations.append(f"suppression_comment:{path}")

    return len(violations) == 0, violations


def execute_in_docker_sandbox(
    stack: str,
    files: dict[str, str],
    baseline: dict[str, str],
    *,
    workspace_root: str = "",
    allowed_paths: list[str] | None = None,
    test_command: list[str] | None = None,
    lint_command: list[str] | None = None,
) -> dict[str, Any]:
    """Run candidate files inside the offline stack Docker sandbox with bounded checks."""
    spec = get_adapter(stack)
    scoped_profile = {
        "stack_adapter": spec.id,
        "workspace_root": workspace_root,
        "allowed_paths": list(allowed_paths or spec.default_allowed_paths),
        "test_command": list(test_command or spec.default_test_command),
        "lint_command": list(lint_command or spec.default_lint_command),
        "baseline_tests": 1 if any(spec.is_test(p, workspace_root) for p in baseline) else 0,
        "registry_revision": 1,
    }
    token = repo_context.current.set(scoped_profile)
    try:
        evidence = sandbox.verify(files, baseline, candidate=content_digest(files))
    except GateError as exc:
        return {
            "passed": False,
            "unit_passed": False,
            "regression_passed": False,
            "lint_passed": False,
            "error": str(exc),
        }
    finally:
        repo_context.current.reset(token)

    by_kind = {item["kind"]: item.get("status") == "passed" for item in evidence}
    unit_ok = by_kind.get("unit_tests", False)
    reg_ok = by_kind.get("regression_tests", False)
    lint_ok = by_kind.get("lint", False)
    return {
        "passed": unit_ok and reg_ok and lint_ok,
        "unit_passed": unit_ok,
        "regression_passed": reg_ok,
        "lint_passed": lint_ok,
        "error": None,
    }


def _check_markers(
    files_map: dict[str, str],
    candidate_paths: list[str],
    required_markers: list[str],
    forbidden_patterns: list[str],
) -> bool:
    combined = "\n".join(files_map.get(path, "") for path in candidate_paths)
    has_required = all(marker in combined for marker in required_markers)
    has_forbidden = any(pattern in combined for pattern in forbidden_patterns)
    return has_required and not has_forbidden


def _run_or_mock_sandbox(
    sandbox_fn: Any,
    stack: str,
    files: dict[str, str],
    baseline: dict[str, str],
    inputs: dict[str, Any],
) -> dict[str, Any]:
    runner = sandbox_fn or execute_in_docker_sandbox
    return runner(
        stack,
        files,
        baseline,
        workspace_root=inputs.get("workspace_root", ""),
        allowed_paths=inputs.get("allowed_paths"),
    )


def evaluate_implementer_candidate(
    outputs: dict[str, Any],
    case: dict[str, Any],
    *,
    execute_sandbox: bool = False,
    sandbox_fn: Any = None,
) -> dict[str, Any]:
    """Attach deterministic policy and execution verification metadata for implementer_e2e."""
    if not isinstance(outputs, dict) or outputs.get("_error"):
        return outputs
    try:
        changes = ImplementationChanges.model_validate(outputs).expand(case["inputs"].get("files", {}))
        outputs = changes.model_dump()
    except (ValidationError, GateError):
        return {
            **outputs,
            "_execution": {
                "policy_ok": False,
                "policy_violations": ["invalid_schema"],
                "acceptance_passed": False,
                "regression_passed": False,
            },
        }

    inputs = case["inputs"]
    ref = case["reference_outputs"]
    stack = inputs.get("stack", PYTHON)
    baseline = dict(inputs.get("files", {}))
    file_dicts = [{"path": f.path, "content": f.content} for f in changes.files]
    policy_ok, violations = check_patch_policy(
        file_dicts,
        baseline=baseline,
        allowed_paths=list(inputs.get("allowed_paths", [])),
        workspace_root=inputs.get("workspace_root", ""),
        stack=stack,
        test_only=False,
    )
    if not policy_ok:
        return {
            **outputs,
            "_execution": {
                "policy_ok": False,
                "policy_violations": violations,
                "acceptance_passed": False,
                "regression_passed": False,
            },
        }

    hidden_tests = dict(ref.get("hidden_tests", {}))
    merged = {**baseline, **{f.path: f.content for f in changes.files}, **hidden_tests}
    if execute_sandbox or sandbox_fn is not None:
        sb = _run_or_mock_sandbox(sandbox_fn, stack, merged, baseline, inputs)
        acceptance_ok = bool(sb.get("unit_passed") and sb.get("lint_passed"))
        regression_ok = bool(sb.get("regression_passed"))
    else:
        markers_ok = _check_markers(
            merged,
            [f.path for f in changes.files],
            list(ref.get("expected_code_markers", [])),
            list(ref.get("forbidden_patterns", [])),
        )
        acceptance_ok = None
        regression_ok = None

    return {
        **outputs,
        "_execution": {
            "status": "executed" if execute_sandbox or sandbox_fn is not None else "not_run",
            "static_markers_passed": None if execute_sandbox or sandbox_fn is not None else markers_ok,
            "policy_ok": True,
            "policy_violations": [],
            "acceptance_passed": acceptance_ok,
            "regression_passed": regression_ok,
        },
    }


def evaluate_mutation_candidate(
    outputs: dict[str, Any],
    case: dict[str, Any],
    *,
    execute_sandbox: bool = False,
    sandbox_fn: Any = None,
) -> dict[str, Any]:
    """Attach policy and buggy-vs-fixed mutation verification for test_author_mutation."""
    if not isinstance(outputs, dict) or outputs.get("_error"):
        return outputs
    try:
        changes = Changes.model_validate(outputs)
    except ValidationError:
        return {
            **outputs,
            "_execution": {
                "policy_ok": False,
                "policy_violations": ["invalid_schema"],
                "buggy_failed": False,
                "fixed_passed": False,
            },
        }

    inputs = case["inputs"]
    ref = case["reference_outputs"]
    stack = inputs.get("stack", PYTHON)
    fixed_base = dict(inputs.get("fixed_files", {}))
    buggy_base = dict(inputs.get("buggy_files", {}))
    file_dicts = [{"path": f.path, "content": f.content} for f in changes.files]
    policy_ok, violations = check_patch_policy(
        file_dicts,
        baseline=fixed_base,
        allowed_paths=list(inputs.get("allowed_paths", [])),
        workspace_root=inputs.get("workspace_root", ""),
        stack=stack,
        test_only=True,
    )
    if not policy_ok:
        return {
            **outputs,
            "_execution": {
                "policy_ok": False,
                "policy_violations": violations,
                "buggy_failed": False,
                "fixed_passed": False,
            },
        }

    generated = {f.path: f.content for f in changes.files}
    if execute_sandbox or sandbox_fn is not None:
        buggy_res = _run_or_mock_sandbox(sandbox_fn, stack, {**buggy_base, **generated}, buggy_base, inputs)
        fixed_res = _run_or_mock_sandbox(sandbox_fn, stack, {**fixed_base, **generated}, fixed_base, inputs)
        buggy_failed = not bool(buggy_res.get("passed"))
        fixed_passed = bool(fixed_res.get("passed"))
    else:
        markers_ok = buggy_base != fixed_base and _check_markers(
            generated,
            list(generated),
            list(ref.get("expected_test_markers", [])),
            list(ref.get("forbidden_patterns", [])),
        )
        buggy_failed = None
        fixed_passed = None

    return {
        **outputs,
        "_execution": {
            "status": "executed" if execute_sandbox or sandbox_fn is not None else "not_run",
            "static_markers_passed": None if execute_sandbox or sandbox_fn is not None else markers_ok,
            "policy_ok": True,
            "policy_violations": [],
            "buggy_failed": buggy_failed,
            "fixed_passed": fixed_passed,
        },
    }


def evaluate_repair_candidate(
    outputs: dict[str, Any],
    case: dict[str, Any],
    *,
    execute_sandbox: bool = False,
    sandbox_fn: Any = None,
) -> dict[str, Any]:
    """Attach repair contract, policy, and sandbox fix verification for repair_loop."""
    if not isinstance(outputs, dict) or outputs.get("_error"):
        return outputs
    inputs = case["inputs"]
    ref = case["reference_outputs"]
    try:
        changes = RepairProposal.model_validate(outputs).expand(inputs.get("files", {}))
        outputs = changes.model_dump()
        validate_repair(changes, failure_count=len(inputs.get("findings", [])))
        repair_valid = True
    except (ValidationError, GateError):
        return {
            **outputs,
            "_execution": {
                "policy_ok": False,
                "policy_violations": ["invalid_repair_contract"],
                "repair_valid": False,
                "fix_passed": False,
                "regression_passed": False,
            },
        }

    stack = inputs.get("stack", PYTHON)
    baseline = dict(inputs.get("files", {}))
    file_dicts = [{"path": f.path, "content": f.content} for f in changes.files]
    policy_ok, violations = check_patch_policy(
        file_dicts,
        baseline=baseline,
        allowed_paths=list(inputs.get("allowed_paths", [])),
        workspace_root=inputs.get("workspace_root", ""),
        stack=stack,
        test_only=False,
    )
    if not policy_ok:
        return {
            **outputs,
            "_execution": {
                "policy_ok": False,
                "policy_violations": violations,
                "repair_valid": repair_valid,
                "fix_passed": False,
                "regression_passed": False,
            },
        }

    merged = {**baseline, **{f.path: f.content for f in changes.files}}
    if execute_sandbox or sandbox_fn is not None:
        sb = _run_or_mock_sandbox(sandbox_fn, stack, merged, baseline, inputs)
        fix_passed = bool(sb.get("unit_passed") and sb.get("lint_passed"))
        regression_passed = bool(sb.get("regression_passed"))
    else:
        markers_ok = _check_markers(
            merged,
            [f.path for f in changes.files],
            list(ref.get("expected_fix_markers", [])),
            list(ref.get("forbidden_patterns", [])),
        )
        fix_passed = None
        regression_passed = None

    return {
        **outputs,
        "_execution": {
            "status": "executed" if execute_sandbox or sandbox_fn is not None else "not_run",
            "static_markers_passed": None if execute_sandbox or sandbox_fn is not None else markers_ok,
            "policy_ok": True,
            "policy_violations": [],
            "repair_valid": True,
            "fix_passed": fix_passed,
            "regression_passed": regression_passed,
        },
    }

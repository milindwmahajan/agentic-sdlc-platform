"""Bounded execution adapters. Commands are presets, never repository shell scripts."""

import json
from pathlib import PurePosixPath

PYTHON = "python-pytest-ruff"
NODE = "node-typescript"
SOURCE_SUFFIXES = {PYTHON: {".py"}, NODE: {".js", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts"}}
MANIFESTS = {
    PYTHON: {"pyproject.toml", "uv.lock", "poetry.lock", "requirements.txt"},
    NODE: {"package.json", "package-lock.json", "pnpm-lock.yaml", "yarn.lock", "tsconfig.json"},
}


def adapter(profile):
    value = profile.get("stack_adapter", PYTHON)
    if value not in SOURCE_SUFFIXES:
        raise ValueError("Unsupported execution adapter")
    return value


def is_test(path, stack=PYTHON):
    if stack == PYTHON:
        return (
            path.startswith("tests/")
            and PurePosixPath(path).name.startswith("test_")
            and path.endswith(".py")
        )
    return PurePosixPath(path).suffix in SOURCE_SUFFIXES[NODE] and (
        path.startswith("tests/")
        or any(marker in PurePosixPath(path).name for marker in (".test.", ".spec."))
    )


def commands(stack, test, lint):
    valid_test = ["pytest", "tests"] if stack == PYTHON else ["node", "--test"]
    valid_lint = (
        [["ruff", "check", "."], ["ruff", "check", "src", "tests"]]
        if stack == PYTHON
        else [["node", "--check"], ["tsc", "--noEmit"]]
    )
    if test != valid_test or lint not in valid_lint:
        raise ValueError(
            "Only structured stack-specific test/lint presets are supported; shell commands and npm scripts are forbidden"
        )


def layout(files, stack):
    if stack == PYTHON:
        if "pyproject.toml" not in files or not any(is_test(p) for p in files):
            raise ValueError("Python adapter requires pyproject.toml and a tests/ Python suite")
        return
    try:
        package = json.loads(files["package.json"])
        if not isinstance(package, dict):
            raise TypeError
    except (KeyError, ValueError, TypeError):
        raise ValueError("Node adapter requires a valid package.json object") from None
    if (
        any(PurePosixPath(p).suffix in {".ts", ".tsx", ".mts", ".cts"} for p in files)
        and "tsconfig.json" not in files
    ):
        raise ValueError("TypeScript source requires tsconfig.json")
    if not any(is_test(p, NODE) for p in files):
        raise ValueError("Node adapter requires *.test.ts/js, *.spec.ts/js or a tests/ suite")


def guidance(profile):
    if adapter(profile) == PYTHON:
        return "Python: pytest tests; Ruff check and formatting. Add NEW tests/test_*.py; acceptance tests use tests/test_acceptance_*.py."
    return (
        "Node/TypeScript: use node:test and node:assert/strict with explicit local imports. "
        "Add NEW tests/*.test.ts or *.test.js; acceptance files use tests/acceptance_*.test.ts/js. "
        "Node 22.14 strips erasable TypeScript types; JSX/TSX, enums, decorators, path aliases and transpilation are unsupported by the native test preset. "
        "The lint preset is " + " ".join(profile.get("lint_command", ["node", "--check"])) + ". "
        "node --check is syntax validation, not type checking. Never run npm scripts or install dependencies. "
        "Only vetted preinstalled dependencies are available; no shell, network, secrets, test hooks or configuration changes. "
        "Preserve existing tests and independently authored acceptance tests."
    )

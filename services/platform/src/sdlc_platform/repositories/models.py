import fnmatch
import re
from pathlib import PurePosixPath
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

# Legacy unscoped records belong to the original pilot regardless of webhook routing.
PILOT = "example/task-tracker-pilot"
PROTECTED = [
    ".github/**",
    "Dockerfile*",
    "**/Dockerfile*",
    "compose*",
    "**/compose*",
    ".env*",
    "**/.env*",
    "*.lock",
    "**/*.lock",
    "*lock*.json",
    "**/*lock*.json",
    "node_modules/**",
    "**/node_modules/**",
    "package.json",
    "**/package.json",
    "pnpm-lock.yaml",
    "**/pnpm-lock.yaml",
    "tsconfig*.json",
    "**/tsconfig*.json",
    "*config.*",
    "**/*config.*",
    "pyproject.toml",
    "requirements*.txt",
    "**/requirements*.txt",
    "sitecustomize.py",
    "usercustomize.py",
    "**/conftest.py",
    "conftest.py",
    "**/sitecustomize.py",
    "**/usercustomize.py",
]
TEST = ["pytest", "tests"]
LINT = ["ruff", "check", "."]


def slug(value):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,99}/[A-Za-z0-9][A-Za-z0-9_.-]{0,99}", value):
        raise ValueError("Use a GitHub owner/repository slug")
    return value.lower()


def path_pattern(value):
    if (
        not re.fullmatch(r"[A-Za-z0-9_.*?/-]{1,180}", value)
        or value.startswith("/")
        or any(part in ("", ".", "..", ".git") for part in value.rstrip("/").split("/"))
    ):
        raise ValueError("Unsafe path pattern")
    if value in ("*", "**", "**/*"):
        raise ValueError("Use an explicit directory or file allowlist, not the entire repository")
    return value


class ModelSelection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    planner: str = Field(min_length=1, max_length=24)
    implementer: str = Field(min_length=1, max_length=24)
    test_author: str = Field(min_length=1, max_length=24)
    code_review: str = Field(min_length=1, max_length=24)
    security_review: str = Field(min_length=1, max_length=24)


class RepositoryInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    slug: str
    display_name: str = Field(min_length=1, max_length=120)
    default_branch: str = Field(default="main", min_length=1, max_length=120)
    workspace_root: str = ""
    model_selection: ModelSelection | None = None
    run_budget_cents: int | None = Field(default=None, strict=True, ge=1, le=1000000)
    execution_call_limit: int | None = Field(default=None, strict=True, ge=5, le=10)
    stack_adapter: str = "python-pytest-ruff"
    allowed_paths: list[str] = Field(
        default_factory=lambda: ["src/**", "tests/test_*.py", "README.md", "docs/**"],
        min_length=1,
        max_length=30,
    )
    protected_paths: list[str] = Field(default_factory=lambda: list(PROTECTED), max_length=60)
    test_command: list[str] = Field(default_factory=lambda: list(TEST))
    lint_command: list[str] = Field(default_factory=lambda: list(LINT))
    merge_mode: Literal["manual"] = "manual"
    plan_approval_mode: Literal["manual", "auto_when_clear"] = "manual"

    _slug = field_validator("slug")(slug)

    @field_validator("workspace_root")
    @classmethod
    def valid_workspace_root(cls, value):
        from ..live.staging import normalize_workspace_root

        return normalize_workspace_root(value)

    @field_validator("stack_adapter")
    @classmethod
    def valid_stack(cls, value):
        from ..stacks import get_adapter

        get_adapter(value)
        return value

    @field_validator("default_branch")
    @classmethod
    def branch(cls, value):
        if (
            not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_./-]*", value)
            or any(x in value for x in ("..", "//"))
            or value.endswith(("/", ".lock"))
        ):
            raise ValueError("Invalid Git branch")
        return value

    @field_validator("allowed_paths", "protected_paths")
    @classmethod
    def paths(cls, values):
        return list(dict.fromkeys(path_pattern(v) for v in values))

    @model_validator(mode="before")
    @classmethod
    def defaults(cls, values):
        if isinstance(values, dict):
            from ..live.staging import normalize_workspace_root, unscoped_path
            from ..stacks import PYTHON, STACK_REGISTRY

            stack_id = values.get("stack_adapter") or PYTHON
            root = normalize_workspace_root(str(values.get("workspace_root") or ""))
            if stack_id in STACK_REGISTRY:
                spec = STACK_REGISTRY[stack_id]
                if stack_id != PYTHON or root:
                    values = dict(values)
                    if stack_id != PYTHON:
                        values.setdefault("test_command", list(spec.default_test_command))
                        values.setdefault("lint_command", list(spec.default_lint_command))
                    if "allowed_paths" not in values or values["allowed_paths"] is None:
                        values["allowed_paths"] = [unscoped_path(p, root) for p in spec.default_allowed_paths]
        return values

    @model_validator(mode="after")
    def presets(self):
        from ..stacks import commands

        commands(self.stack_adapter, self.test_command, self.lint_command)
        return self

    @classmethod
    def lint(cls, value):
        # Legacy Python broker interface.
        if value not in (LINT, ["ruff", "check", "src", "tests"]):
            raise ValueError("Only structured ruff check presets are supported")
        return value


def matches(path, patterns):
    return any(path.startswith(p) if p.endswith("/") else fnmatch.fnmatchcase(path, p) for p in patterns)


def allowed(path, profile):
    from ..live.policy import safe_path
    from ..stacks import adapter, get_adapter

    name = PurePosixPath(path).name.lower()
    if (
        not safe_path(path)
        or any(x in name for x in ("secret", "credential"))
        or name.endswith((".pem", ".key", ".p12"))
    ):
        return False
    stack_protected = list(get_adapter(adapter(profile)).protected_paths)
    return not matches(path, [*PROTECTED, *stack_protected, *profile.get("protected_paths", [])]) and matches(
        path, profile["allowed_paths"]
    )

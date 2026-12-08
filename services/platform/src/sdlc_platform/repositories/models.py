import fnmatch
import os
import re
from pathlib import PurePosixPath
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

PILOT = os.environ.get("TICKET_REPOSITORY", "example/task-tracker-pilot")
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


class RepositoryInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    slug: str
    display_name: str = Field(min_length=1, max_length=120)
    default_branch: str = Field(default="main", min_length=1, max_length=120)
    stack_adapter: Literal["python-pytest-ruff", "node-typescript"] = "python-pytest-ruff"
    allowed_paths: list[str] = Field(
        default_factory=lambda: ["src/**", "tests/test_*.py", "README.md", "docs/**"],
        min_length=1,
        max_length=30,
    )
    protected_paths: list[str] = Field(default_factory=lambda: list(PROTECTED), max_length=60)
    test_command: list[str] = Field(default_factory=lambda: list(TEST))
    lint_command: list[str] = Field(default_factory=lambda: list(LINT))
    merge_mode: Literal["manual"] = "manual"

    _slug = field_validator("slug")(slug)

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
        if isinstance(values, dict) and values.get("stack_adapter") == "node-typescript":
            values = dict(values)
            values.setdefault("test_command", ["node", "--test"])
            values.setdefault("lint_command", ["node", "--check"])
            values.setdefault("allowed_paths", ["src/**", "tests/**", "README.md", "docs/**"])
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

    name = PurePosixPath(path).name.lower()
    if (
        not safe_path(path)
        or any(x in name for x in ("secret", "credential"))
        or name.endswith((".pem", ".key", ".p12"))
    ):
        return False
    return not matches(path, [*PROTECTED, *profile.get("protected_paths", [])]) and matches(
        path, profile["allowed_paths"]
    )

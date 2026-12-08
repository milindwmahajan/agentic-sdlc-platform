"""Binary-safe patch-overlay staging and monorepo workspace scoping."""

from __future__ import annotations

import io
import re
import tarfile
from collections.abc import Callable
from pathlib import Path, PurePosixPath

from .policy import GateError, safe_path

EXCLUDED_DIRS = frozenset(
    {
        ".git",
        "node_modules",
        "bin",
        "obj",
        "target",
        ".venv",
        "__pycache__",
        ".pytest_cache",
        ".ruff_cache",
        "dist",
        "build",
        ".angular",
    }
)
MAX_STAGE_FILES = 5000
MAX_STAGE_BYTES = 50 * 1024 * 1024
_WORKSPACE_ROOT_RE = re.compile(r"^[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*$")


def normalize_workspace_root(value: str) -> str:
    """Validate and normalize an optional monorepo workspace subdirectory."""
    cleaned = value.strip()
    if not cleaned:
        return ""
    if len(cleaned) > 120 or cleaned.startswith("/") or cleaned.endswith("/") or "\\" in cleaned:
        raise ValueError("Unsafe workspace subdirectory")
    parts = cleaned.split("/")
    if any(part in {"", ".", "..", ".git"} for part in parts) or not _WORKSPACE_ROOT_RE.fullmatch(cleaned):
        raise ValueError("Unsafe workspace subdirectory")
    return cleaned


def is_excluded(path: str) -> bool:
    """Return True if any path segment belongs to generated/vendor cache directories."""
    return any(part in EXCLUDED_DIRS for part in PurePosixPath(path).parts)


def scoped_path(path: str, workspace_root: str) -> str | None:
    """Strip *workspace_root* prefix when scoping a monorepo, returning None if outside."""
    if not workspace_root:
        return path
    prefix = workspace_root + "/"
    if not path.startswith(prefix):
        return None
    rel = path[len(prefix) :]
    return rel or None


def unscoped_path(rel_path: str, workspace_root: str) -> str:
    """Re-attach *workspace_root* prefix to a workspace-relative path."""
    if not workspace_root:
        return rel_path
    return f"{workspace_root}/{rel_path}"


def _strip_tar_root(raw_name: str) -> str | None:
    normalized = PurePosixPath(raw_name.lstrip("./")).as_posix()
    if not normalized or normalized == ".":
        return None
    parts = normalized.split("/", 1)
    if len(parts) == 1:
        return None
    return parts[1]


def extract_tarball_safe(
    tar_bytes: bytes,
    dest: Path,
    workspace_root: str = "",
    *,
    max_files: int = MAX_STAGE_FILES,
    max_bytes: int = MAX_STAGE_BYTES,
) -> dict:
    """Extract a ``tar.gz`` commit snapshot safely, preserving binaries and rejecting links."""
    dest.mkdir(parents=True, exist_ok=True)
    dest_resolved = dest.resolve()
    file_count = 0
    total_bytes = 0
    binary_files: list[str] = []

    try:
        stream = io.BytesIO(tar_bytes)
        with tarfile.open(fileobj=stream, mode="r:gz") as archive:
            for member in archive.getmembers():
                if member.isdir():
                    continue
                if member.issym() or member.islnk() or not member.isreg():
                    raise GateError("Archive contains unsupported symbolic link or special entry")
                repo_path = _strip_tar_root(member.name)
                if not repo_path or not safe_path(repo_path) or is_excluded(repo_path):
                    continue
                rel_path = scoped_path(repo_path, workspace_root)
                if rel_path is None or not safe_path(rel_path):
                    continue
                target = (dest / rel_path).resolve()
                if target == dest_resolved or not target.is_relative_to(dest_resolved):
                    raise GateError("Archive entry escapes staging directory")
                file_count += 1
                remaining = max_bytes - total_bytes + 1
                extracted = archive.extractfile(member)
                payload = extracted.read(remaining) if extracted else b""
                total_bytes += max(member.size, len(payload))
                if file_count > max_files or total_bytes > max_bytes:
                    raise GateError("Repository snapshot exceeds safe staging limits")
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(payload)
                if b"\x00" in payload[:1024]:
                    binary_files.append(rel_path)
    except tarfile.TarError as exc:
        raise GateError("Invalid repository tarball archive") from exc

    return {"file_count": file_count, "total_bytes": total_bytes, "binary_files": binary_files}


def compute_overlay(files: dict[str, str], baseline: dict[str, str]) -> dict[str, str]:
    """Return only candidate text files added or modified compared to *baseline*."""
    return {path: content for path, content in files.items() if baseline.get(path) != content}


def apply_overlay(root: Path, overlay: dict[str, str], *, workspace_root: str = "") -> None:
    """Apply validated candidate text overlays onto an extracted workspace directory."""
    for path, content in overlay.items():
        if not safe_path(path):
            raise GateError("Unsafe sandbox input path")
        rel_path = scoped_path(path, workspace_root)
        if rel_path is None or not safe_path(rel_path):
            continue
        target = root / rel_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content)


def _write_text_tree(root: Path, files: dict[str, str], *, workspace_root: str = "") -> None:
    root.mkdir(parents=True, exist_ok=True)
    for path, content in files.items():
        if not safe_path(path):
            raise GateError("Unsafe sandbox input path")
        rel_path = scoped_path(path, workspace_root)
        if rel_path is None or not safe_path(rel_path):
            continue
        target = root / rel_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content)


def stage_workspace(
    dest: Path,
    *,
    files: dict[str, str],
    baseline: dict[str, str],
    base_tarball: bytes | None = None,
    workspace_root: str = "",
    regression: bool = False,
    is_test_fn: Callable[[str], bool] | None = None,
) -> None:
    """Stage ``/input`` or ``/regression`` via tarball overlay or text-tree fallback."""
    test_check = is_test_fn or (lambda p: p.startswith("tests/"))
    if base_tarball is not None:
        extract_tarball_safe(base_tarball, dest, workspace_root=workspace_root)
        overlay = compute_overlay(files, baseline)
        if regression:
            overlay = {
                p: c
                for p, c in overlay.items()
                if not (p.startswith("tests/") or test_check(scoped_path(p, workspace_root) or p))
            }
        apply_overlay(dest, overlay, workspace_root=workspace_root)
        return

    if regression:
        partitioned = {
            **{
                p: c
                for p, c in files.items()
                if not (p.startswith("tests/") or test_check(scoped_path(p, workspace_root) or p))
            },
            **{
                p: c
                for p, c in baseline.items()
                if p.startswith("tests/") or test_check(scoped_path(p, workspace_root) or p)
            },
        }
        _write_text_tree(dest, partitioned, workspace_root=workspace_root)
        return

    _write_text_tree(dest, files, workspace_root=workspace_root)

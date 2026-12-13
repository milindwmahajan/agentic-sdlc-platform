"""Trusted Docker broker. No candidate commands, mounts, images, or environment accepted."""

import json
import os
import re
import selectors
import subprocess
import tempfile
import time
from pathlib import Path, PurePosixPath
from uuid import uuid4

from ..stacks import PYTHON, adapter, commands, get_adapter, is_test
from . import diagnostics, tracing
from .policy import GateError, profile, safe_path
from .repair_context import REPAIR_TEST_CHECKS


def docker(*args, timeout=30, check=True):
    try:
        result = subprocess.run(
            ["docker", *args], capture_output=True, text=True, timeout=timeout, check=False
        )
    except (subprocess.TimeoutExpired, OSError):
        raise GateError("Sandbox controller timed out or Docker is unavailable") from None
    if check and result.returncode:
        raise GateError("Sandbox Docker operation failed; inspect local Docker health")
    return result


def image_id() -> str:
    spec = get_adapter(adapter(profile()))
    image = profile().get("sandbox_image") or os.environ.get(spec.image_env_var, "")
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", image):
        raise GateError(
            "Configure the immutable stack-specific sandbox image ID after building its trusted image"
        )
    docker("image", "inspect", image)
    return image


def supports_repair_focus(image: str) -> bool:
    return (
        adapter(profile()) == PYTHON
        and docker(
            "image", "inspect", "--format", '{{index .Config.Labels "sdlc.repair-focus"}}', image
        ).stdout.strip()
        == "1"
    )


MAX_LOG_BYTES = 400_000
FORMAT_OVERHEAD_BYTES = 65_536


def output_limit(formatter_input: dict[str, str] | None) -> int:
    """Only format mode returns a complete JSON file map alongside diagnostics."""
    if formatter_input is None:
        return MAX_LOG_BYTES
    from .policy import MAX_REPO_BYTES

    # Budget for escaped source, formatting changes and bounded diagnostics.
    # Neither a reported output length nor any candidate setting controls this cap.
    size = len(json.dumps({"files": formatter_input}, ensure_ascii=True))
    return min(2 * MAX_REPO_BYTES, max(MAX_LOG_BYTES, size + FORMAT_OVERHEAD_BYTES))


def execute(name: str, *, formatter_input: dict[str, str] | None = None) -> tuple[int, bytes]:
    """Bound output as it arrives, including output from hostile source code."""
    byte_limit = output_limit(formatter_input)
    timeout_s = get_adapter(adapter(profile())).resource_profile.timeout_s
    process = subprocess.Popen(
        ["docker", "start", "--attach", name], stdout=subprocess.PIPE, stderr=subprocess.STDOUT
    )
    output = bytearray()
    deadline = time.monotonic() + timeout_s
    try:
        with selectors.DefaultSelector() as selector:
            selector.register(process.stdout, selectors.EVENT_READ)
            while True:
                if time.monotonic() > deadline:
                    raise GateError("Sandbox exceeded execution deadline")
                if not selector.select(timeout=1):
                    continue
                chunk = os.read(process.stdout.fileno(), 8192)
                if not chunk:
                    break
                output.extend(chunk)
                if len(output) > byte_limit:
                    raise GateError("Sandbox output exceeds limit")
        return process.wait(timeout=10), bytes(output)
    finally:
        if process.poll() is None:
            process.kill()
        process.wait()
        process.stdout.close()


def write_files(root: Path, files: dict):
    root.mkdir()
    for name, content in files.items():
        if not safe_path(name):
            raise GateError("Unsafe sandbox input path")
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content)


class CodeCheckError(GateError):
    def __init__(self, issues, files):
        super().__init__("Generated code failed trusted lint/format normalization")
        self.issues = issues
        self.files = files


def regression_files(files, baseline):
    # Existing tests may load repository-relative README, fixtures and configuration.
    # Preserve their paths, but exercise the candidate's source/docs, not old source.
    current_profile = profile()
    stack_id = adapter(current_profile)
    ws_root = current_profile.get("workspace_root", "")
    return {
        **{p: c for p, c in files.items() if not (p.startswith("tests/") or is_test(p, stack_id, ws_root))},
        **{p: c for p, c in baseline.items() if p.startswith("tests/") or is_test(p, stack_id, ws_root)},
    }


def verify(
    files: dict[str, str],
    baseline: dict[str, str],
    candidate: str,
    *,
    normalize: bool = False,
    base_tarball: bytes | None = None,
    focus: str | None = None,
):
    from ..operations import require_disk
    from .staging import stage_workspace, unscoped_path

    require_disk()
    image = image_id()
    spec = get_adapter(adapter(profile()))
    if focus is not None and (normalize or focus not in REPAIR_TEST_CHECKS or spec.id != PYTHON):
        raise GateError("Unsupported focused sandbox check")
    phase = "format" if normalize else focus or "verify"
    limits = spec.resource_profile
    workspace_root = profile().get("workspace_root", "")
    name = "sdlc-test-" + str(uuid4())
    staged_image = None
    with tempfile.TemporaryDirectory(prefix="sdlc-sandbox-") as tmp:
        root = Path(tmp)
        if base_tarball is not None or workspace_root:
            stage_workspace(
                root / "input",
                files=files,
                baseline=baseline,
                base_tarball=base_tarball,
                workspace_root=workspace_root,
                regression=False,
                is_test_fn=spec.is_test,
            )
            stage_workspace(
                root / "regression",
                files=files,
                baseline=baseline,
                base_tarball=base_tarball,
                workspace_root=workspace_root,
                regression=True,
                is_test_fn=spec.is_test,
            )
        else:
            write_files(root / "input", files)
            write_files(
                root / "regression",
                regression_files(files, baseline),
            )
        try:
            # Copy into a STOPPED transfer container, then seal its filesystem into an
            # ephemeral image. No host mounts and no generated Dockerfile are needed.
            docker("create", "--name", name, "--label", "sdlc.sandbox=true", "--network", "none", image)
            docker("cp", str(root / "input"), name + ":/input")
            docker("cp", str(root / "regression"), name + ":/regression")
            if profile().get("registry_revision") or spec.id != PYTHON:
                stack = spec.id
                test = profile().get("test_command", list(spec.default_test_command))
                command = profile()["lint_command"]
                commands(stack, test, command)
                (root / "policy.json").write_text(json.dumps({"lint_command": command, "test_command": test}))
                docker("cp", str(root / "policy.json"), name + ":/sdlc-policy.json")
            staged_image = docker("commit", name).stdout.strip()
            docker("rm", name)
            docker(
                "create",
                "--name",
                name,
                "--label",
                "sdlc.sandbox=true",
                "--network",
                "none",
                "--read-only",
                "--user",
                "10001:10001",
                "--cap-drop",
                "ALL",
                "--security-opt",
                "no-new-privileges",
                "--pids-limit",
                str(limits.pids_limit),
                "--memory",
                limits.memory,
                "--cpus",
                limits.cpus,
                "--ulimit",
                f"fsize={limits.fsize_limit}:{limits.fsize_limit}",
                "--log-driver",
                "none",
                "--tmpfs",
                f"/tmp:rw,nosuid,nodev,size={limits.tmpfs_size},mode=1777",
                staged_image,
                *([phase] if normalize or focus else []),
            )
            started = time.monotonic()
            diagnostics.emit("sandbox_started", stage=phase, file_count=len(files))
            with tracing.sandbox_span(
                phase,
                len(files),
                stack_adapter=spec.id,
            ) as span:
                code, output = execute(name, formatter_input=files) if normalize else execute(name)
                duration = diagnostics.elapsed(started)
                span.set_outputs(
                    {
                        "exit_code": code,
                        "output_bytes": len(output),
                        "duration_ms": duration,
                    }
                )
            diagnostics.emit(
                "sandbox_completed",
                stage=phase,
                exit_code=code,
                output_bytes=len(output),
                duration_ms=duration,
            )
            evidence = json.loads(output)
            if normalize:
                if not isinstance(evidence.get("files"), dict):
                    raise GateError("Formatter returned invalid files")
                raw_normalized = evidence["files"]
                normalized = (
                    {unscoped_path(k, workspace_root): v for k, v in raw_normalized.items()}
                    if workspace_root
                    else raw_normalized
                )
                from . import policy

                if (
                    normalized.keys() != files.keys()
                    or not all(isinstance(c, str) for c in normalized.values())
                    or sum(len(c.encode()) for c in normalized.values()) > policy.MAX_REPO_BYTES
                    or any(
                        normalized[p] != c
                        for p, c in files.items()
                        if PurePosixPath(p).suffix not in spec.normalizable_suffixes
                        or ((p.startswith("tests/") or spec.is_test(p, workspace_root)) and p in baseline)
                    )
                ):
                    raise GateError("Formatter changed protected files")
                if code:
                    issues = evidence.get("issues")
                    if not isinstance(issues, list) or not issues:
                        raise GateError("Formatter failed without actionable diagnostics")
                    safe_issues = []
                    for item in issues[:40]:
                        if isinstance(item, dict) and isinstance(item.get("path"), str) and workspace_root:
                            item = {**item, "path": unscoped_path(item["path"], workspace_root)}
                        if (
                            not isinstance(item, dict)
                            or item.get("path") not in files
                            or not re.fullmatch(r"[A-Za-z0-9-]{1,32}", str(item.get("code", "")))
                            or type(item.get("line")) is not int
                            or type(item.get("column")) is not int
                        ):
                            raise GateError("Formatter returned invalid issue metadata")
                        safe_issues.append({k: item[k] for k in ("code", "path", "line", "column")})
                    diagnostics.emit("code_check_failed", validation=safe_issues)
                    raise CodeCheckError(safe_issues, normalized)
                return normalized
            kinds = {e.get("kind") for e in evidence}
            expected = {focus} if focus else {"unit_tests", "regression_tests", "lint"}
            if len(evidence) != len(expected) or kinds != expected:
                raise GateError("Sandbox evidence incomplete")
            if code == 1 and all(e.get("status") == "passed" for e in evidence):
                raise GateError("Sandbox exit status contradicts passing evidence")
            for item in evidence:
                item["candidate"] = candidate
                item["image"] = image
                if code not in (0, 1) or (
                    item["kind"].endswith("tests")
                    and (
                        item.get("tests", 0) < profile()["baseline_tests"]
                        or any(item.get(k, 0) != 0 for k in ("failures", "errors", "skipped"))
                    )
                ):
                    item["status"] = "failed"
            return evidence
        finally:
            for args in [("rm", "-f", name), *(([("image", "rm", staged_image)]) if staged_image else [])]:
                try:
                    result = docker(*args, timeout=20, check=False)
                    if result.returncode:
                        diagnostics.emit("sandbox_cleanup_failed")
                except GateError:
                    diagnostics.emit("sandbox_cleanup_failed")

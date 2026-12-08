"""Offline .NET verification harness executing with --network none and TRX XML parsing."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

VALID_LINT = {
    ("dotnet", "build", "--no-restore"),
    ("dotnet", "format", "--verify-no-changes", "--no-restore"),
}
VALID_TEST = {("dotnet", "test", "--no-build")}


def parse_trx_xml(xml_text: str) -> dict:
    """Parse a .NET TRX test report deterministically into the standard test evidence contract."""
    root = ET.fromstring(xml_text)
    ns_match = re.match(r"\{([^}]+)\}", root.tag)
    ns = {"t": ns_match.group(1)} if ns_match else {}
    prefix = "t:" if ns else ""

    counters = root.find(f".//{prefix}Counters", ns)
    total = int(counters.attrib.get("total", "0")) if counters is not None else 0
    failed = int(counters.attrib.get("failed", "0")) if counters is not None else 0
    errors = int(counters.attrib.get("error", "0")) if counters is not None else 0
    executed = int(counters.attrib.get("executed", "0")) if counters is not None else 0
    not_executed = (
        int(counters.attrib.get("notExecuted", str(max(0, total - executed)))) if counters is not None else 0
    )

    modules: set[str] = set()
    for unit_test in root.findall(f".//{prefix}UnitTest", ns):
        tm = unit_test.find(f"{prefix}TestMethod", ns)
        if tm is not None and tm.attrib.get("className"):
            modules.add(tm.attrib["className"].split(",")[0].strip())

    return {
        "tests": total,
        "failures": failed,
        "errors": errors,
        "skipped": not_executed,
        "test_modules": sorted(modules),
    }


def _run(argv: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    env = {
        "PATH": os.environ.get("PATH", "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"),
        "HOME": "/tmp",
        "TMPDIR": "/tmp",
        "DOTNET_CLI_HOME": "/tmp",
        "DOTNET_SKIP_FIRST_TIME_EXPERIENCE": "1",
        "DOTNET_CLI_TELEMETRY_OPTOUT": "1",
        "NUGET_PACKAGES": "/opt/nuget",
    }
    return subprocess.run(argv, cwd=cwd, capture_output=True, text=True, timeout=360, env=env, check=False)


def _stage(source: Path, dest: Path) -> None:
    if dest.exists():
        shutil.rmtree(dest)
    shutil.copytree(source, dest)


def _input_files(input_root: Path = Path("/input")) -> dict[str, str]:
    files: dict[str, str] = {}
    for p in sorted(input_root.rglob("*")):
        if p.is_file():
            try:
                files[p.relative_to(input_root).as_posix()] = p.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
    return files


def _normalize_issue_path(raw_path: str, input_files: list[str]) -> str:
    cleaned = raw_path.replace("\\", "/").strip()
    for prefix in ("/tmp/work/", "./", "work/"):
        cleaned = cleaned.removeprefix(prefix)
    if cleaned in input_files:
        return cleaned
    return next((p for p in input_files if p.endswith(".cs")), input_files[0] if input_files else cleaned)


def _lint(work: Path, preset: list[str], input_files: list[str]) -> dict:
    build = _run(["dotnet", "build", "--no-restore", "--nologo"], work)
    issues: list[dict] = []
    combined = (build.stdout + "\n" + build.stderr)[-12000:]
    if build.returncode != 0:
        for line in combined.splitlines():
            match = re.search(r"([^\s(]+\.cs)\((\d+),(\d+)\): error ([A-Z0-9]+):", line)
            if match:
                issues.append(
                    {
                        "code": match.group(4),
                        "path": _normalize_issue_path(match.group(1), input_files),
                        "line": int(match.group(2)),
                        "column": int(match.group(3)),
                    }
                )
        if not issues:
            issues.append(
                {"code": "CSBUILD", "path": _normalize_issue_path("", input_files), "line": 1, "column": 1}
            )
    elif tuple(preset) == ("dotnet", "format", "--verify-no-changes", "--no-restore"):
        fmt = _run(["dotnet", "format", "--verify-no-changes", "--no-restore"], work)
        combined = (combined + "\n" + fmt.stdout + fmt.stderr)[-12000:]
        if fmt.returncode != 0:
            issues.append(
                {
                    "code": "DOTNET-FORMAT",
                    "path": _normalize_issue_path("", input_files),
                    "line": 1,
                    "column": 1,
                }
            )
    return {
        "kind": "lint",
        "status": "failed" if issues else "passed",
        "tests": None,
        "summary": combined or "dotnet build --no-restore passed",
        "issues": issues,
    }


def _run_tests(work: Path, kind: str) -> dict:
    build = _run(["dotnet", "build", "--no-restore", "--nologo"], work)
    trx_dir = Path("/tmp") / f"trx-{kind}"
    if trx_dir.exists():
        shutil.rmtree(trx_dir)
    trx_dir.mkdir(parents=True, exist_ok=True)
    res = _run(
        [
            "dotnet",
            "test",
            "--no-build",
            "--results-directory",
            str(trx_dir),
            "--logger",
            "trx;LogFileName=results.trx",
        ],
        work,
    )
    trx_file = trx_dir / "results.trx"
    if build.returncode != 0 or not trx_file.is_file():
        return {
            "kind": kind,
            "status": "failed",
            "tests": 0,
            "failures": 0,
            "errors": 1,
            "skipped": 0,
            "test_modules": [],
            "summary": (build.stdout + build.stderr + res.stdout + res.stderr)[-12000:],
        }
    counts = parse_trx_xml(trx_file.read_text(encoding="utf-8"))
    passed = (
        res.returncode == 0
        and counts["tests"] > 0
        and counts["failures"] == 0
        and counts["errors"] == 0
        and counts["skipped"] == 0
    )
    return {
        "kind": kind,
        "status": "passed" if passed else "failed",
        **counts,
        "summary": (res.stdout + res.stderr)[-12000:] or f"{counts['tests']} tests executed",
    }


def main() -> int:
    try:
        policy = json.loads(Path("/sdlc-policy.json").read_text(encoding="utf-8"))
        if (
            tuple(policy.get("test_command", ())) not in VALID_TEST
            or tuple(policy.get("lint_command", ())) not in VALID_LINT
        ):
            raise ValueError("Unsupported .NET policy preset")
        work = Path("/tmp/work")
        _stage(Path("/input"), work)
        files = _input_files()
        lint = _lint(work, policy["lint_command"], sorted(files))
        if len(sys.argv) == 2 and sys.argv[1] == "format":
            print(json.dumps({"files": files, "issues": lint["issues"]}))
            return 0 if lint["status"] == "passed" else 1
        reg_work = Path("/tmp/regression")
        _stage(Path("/regression"), reg_work)
        evidence = [lint, _run_tests(work, "unit_tests"), _run_tests(reg_work, "regression_tests")]
        print(json.dumps(evidence))
        return 0 if all(item["status"] == "passed" for item in evidence) else 1
    except (OSError, ValueError, json.JSONDecodeError, ET.ParseError, subprocess.SubprocessError) as exc:
        print(str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())

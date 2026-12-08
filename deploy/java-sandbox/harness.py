"""Offline Java 21 + Maven verification harness with deterministic Surefire XML parsing."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

VALID_TEST = {("mvn", "-B", "-o", "test")}
VALID_LINT = {("mvn", "-B", "-o", "test-compile"), ("mvn", "-B", "-o", "checkstyle:check")}


def parse_surefire_reports(report_dir: Path) -> dict:
    """Aggregate Surefire ``TEST-*.xml`` reports into exact test counts and collected classes."""
    tests = 0
    failures = 0
    errors = 0
    skipped = 0
    modules: set[str] = set()
    for xml_file in sorted(report_dir.glob("TEST-*.xml")):
        root = ET.fromstring(xml_file.read_text(encoding="utf-8"))
        suite_tests = int(root.attrib.get("tests", "0"))
        suite_failures = int(root.attrib.get("failures", "0"))
        suite_errors = int(root.attrib.get("errors", "0"))
        suite_skipped = int(root.attrib.get("skipped", "0"))
        tests += suite_tests
        failures += suite_failures
        errors += suite_errors
        skipped += suite_skipped
        if root.attrib.get("name"):
            modules.add(root.attrib["name"].strip())
        for tc in root.findall("testcase"):
            cls = tc.attrib.get("classname")
            if cls:
                modules.add(cls.strip())
    return {
        "tests": tests,
        "failures": failures,
        "errors": errors,
        "skipped": skipped,
        "test_modules": sorted(modules),
    }


def _run(argv: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    env = {
        "PATH": os.environ.get("PATH", "/opt/java/openjdk/bin:/usr/local/bin:/usr/bin:/bin"),
        "HOME": "/tmp",
        "TMPDIR": "/tmp",
        "MAVEN_OPTS": os.environ.get("MAVEN_OPTS", "-Xmx1024m"),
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
    return next((p for p in input_files if p.endswith(".java")), input_files[0] if input_files else cleaned)


def _lint(work: Path, preset: list[str], input_files: list[str]) -> dict:
    compile_res = _run(["mvn", "-B", "-o", "-Dmaven.repo.local=/opt/m2", "test-compile"], work)
    combined = (compile_res.stdout + "\n" + compile_res.stderr)[-12000:]
    issues: list[dict] = []
    if compile_res.returncode != 0:
        for line in combined.splitlines():
            match = re.search(r"([^\s:]+\.java):\[(\d+),(\d+)\]", line)
            if match:
                issues.append(
                    {
                        "code": "JAVAC",
                        "path": _normalize_issue_path(match.group(1), input_files),
                        "line": int(match.group(2)),
                        "column": int(match.group(3)),
                    }
                )
        if not issues:
            issues.append(
                {"code": "JAVAC", "path": _normalize_issue_path("", input_files), "line": 1, "column": 1}
            )
    elif tuple(preset) == ("mvn", "-B", "-o", "checkstyle:check"):
        cs = _run(["mvn", "-B", "-o", "-Dmaven.repo.local=/opt/m2", "checkstyle:check"], work)
        combined = (combined + "\n" + cs.stdout + cs.stderr)[-12000:]
        if cs.returncode != 0:
            issues.append(
                {"code": "CHECKSTYLE", "path": _normalize_issue_path("", input_files), "line": 1, "column": 1}
            )
    return {
        "kind": "lint",
        "status": "failed" if issues else "passed",
        "tests": None,
        "summary": combined or "mvn test-compile passed",
        "issues": issues,
    }


def _run_tests(work: Path, kind: str) -> dict:
    res = _run(["mvn", "-B", "-o", "-Dmaven.repo.local=/opt/m2", "test"], work)
    reports = work / "target" / "surefire-reports"
    counts = (
        parse_surefire_reports(reports)
        if reports.is_dir()
        else {"tests": 0, "failures": 0, "errors": 1, "skipped": 0, "test_modules": []}
    )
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
            raise ValueError("Unsupported Java Maven policy preset")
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

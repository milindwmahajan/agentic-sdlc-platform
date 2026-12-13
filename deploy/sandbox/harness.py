"""Fixed harness baked into the image, not taken from the candidate repository.

This is a cooperative-code pilot, not a proof against malicious Python code
forging a report inside its own process/container. CI and human review remain required.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

from normalize import wrap_literals

work = Path("/tmp/work")
shutil.copytree("/input", work)
os.chdir(work)
os.environ["PYTHONPATH"] = str(work / "src") + os.pathsep + str(work)
lint_targets = ["src", "tests"]
if Path("/sdlc-policy.json").exists():
    preset = json.loads(Path("/sdlc-policy.json").read_text())["lint_command"]
    if preset not in (["ruff", "check", "."], ["ruff", "check", "src", "tests"]):
        raise SystemExit("Unsupported trusted command preset")
    lint_targets = preset[2:]


def command(args, limit=10000):
    result = subprocess.run(args, timeout=90, capture_output=True, text=True, check=False)
    return result.returncode, (result.stdout + result.stderr)[-limit:]


if len(sys.argv) == 2 and sys.argv[1] == "format":
    command(["ruff", "check", "--fix", *lint_targets])
    fmtcode, _ = command(["ruff", "format", *lint_targets])
    code, lint_json = command(["ruff", "check", "--output-format", "json", *lint_targets], limit=300000)
    # Ruff does not split long string literals. Only apply AST-identical rewrites,
    # then ask the same repository lint/format checks to validate the result.
    if code and not fmtcode:
        try:
            findings = json.loads(lint_json)
            paths = {item["filename"] for item in findings if item.get("code") == "E501"}
            for name in paths:
                path = Path(name)
                relative = path.relative_to(work)
                if relative.parts[0] not in {"src", "tests"} or path.suffix != ".py":
                    continue
                rows = {
                    item["location"]["row"]
                    for item in findings
                    if item.get("code") == "E501" and item["filename"] == name
                }
                # E501 reports the first disallowed column, which is limit + 1.
                width = min(
                    item["location"]["column"] - 1
                    for item in findings
                    if item.get("code") == "E501" and item["filename"] == name
                )
                path.write_text(wrap_literals(path.read_text(), rows, width))
            fmtcode, _ = command(["ruff", "format", *lint_targets])
            code, lint_json = command(
                ["ruff", "check", "--output-format", "json", *lint_targets], limit=300000
            )
        except (ValueError, KeyError, TypeError):
            pass  # Preserve the original failed check; never infer success.
    normalized = {
        str(p.relative_to("/input")): (work / p.relative_to("/input")).read_text()
        for p in Path("/input").rglob("*")
        if p.is_file()
    }
    if code or fmtcode:
        try:
            findings = json.loads(lint_json)
            issues = [
                {
                    "code": item.get("code") or "invalid-syntax",
                    "path": str(Path(item["filename"]).relative_to(work)),
                    "line": item["location"]["row"],
                    "column": item["location"]["column"],
                }
                for item in findings[:40]
            ]
        except (ValueError, KeyError, TypeError):
            issues = [{"code": "format-failed", "path": "", "line": 0, "column": 0}]
        print(
            json.dumps(
                {
                    "error": "Generated code failed lint or syntax checks",
                    "issues": issues,
                    "files": normalized,
                }
            )
        )
        raise SystemExit(1)
    print(json.dumps({"files": normalized}), flush=True)
    raise SystemExit(0)


def suite(name, target):
    report = Path("/tmp/" + name + ".xml")
    code, log = command(
        ["python", "-m", "pytest", "-p", "no:cacheprovider", "-q", "--junitxml=" + str(report), target]
    )
    counts = {k: 0 for k in ["tests", "failures", "errors", "skipped"]}
    modules = []
    cases = []
    if report.exists():
        root = ET.parse(report).getroot()
        modules = sorted({item.get("classname", "") for item in root.iter("testcase")})
        for case in root.iter("testcase"):
            test = case.get("name", "").split("[", 1)[0]
            module = case.get("classname", "")
            if len(cases) < 300 and re.fullmatch(r"test_ac[1-9][0-9]*_[A-Za-z0-9_]{1,120}", test):
                status = (
                    "skipped"
                    if case.find("skipped") is not None
                    else (
                        "failed" if any(case.find(k) is not None for k in ("error", "failure")) else "passed"
                    )
                )
                cases.append({"module": module[:200], "test": test, "status": status})
        for item in root.iter("testsuite"):
            for key in counts:
                counts[key] += int(item.get(key, "0"))
    passed = code == 0 and counts["tests"] > 0 and all(counts[k] == 0 for k in counts if k != "tests")
    return {
        "kind": name,
        "status": "passed" if passed else "failed",
        **counts,
        "test_modules": modules,
        "criterion_cases": cases,
        "summary": log,
    }


results = []
try:
    if len(sys.argv) == 2 and sys.argv[1] in {"unit_tests", "regression_tests"}:
        name = sys.argv[1]
        result = suite(name, "tests" if name == "unit_tests" else "/regression")
        print(json.dumps([result]), flush=True)
        raise SystemExit(0 if result["status"] == "passed" else 1)
    code, lint = command(["ruff", "check", *lint_targets])
    fmtcode, fmt = command(["ruff", "format", "--check", *lint_targets])
    results.append(
        {
            "kind": "lint",
            "status": "passed" if code == fmtcode == 0 else "failed",
            "tests": None,
            "summary": lint + fmt,
        }
    )
    results.append(suite("unit_tests", "tests"))
    results.append(suite("regression_tests", "/regression"))
except Exception:  # noqa: BLE001 -- report a failed harness, never a pass
    results.append(
        {"kind": "execution", "status": "failed", "tests": 0, "summary": "Harness failed or timed out"}
    )
print(json.dumps(results), flush=True)
raise SystemExit(0 if len(results) == 3 and all(r["status"] == "passed" for r in results) else 1)

"""7-check Stack Harness Conformance Suite.

Certifies that a stack runtime image (Python, Node, .NET, Java, Angular, or
custom organizational runtime) enforces offline containment and emits the
immutable 3-part JSON verification contract expected by ``sandbox.py``.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PLATFORM_SRC = ROOT / "services" / "platform" / "src"
if str(PLATFORM_SRC) not in sys.path:
    sys.path.insert(0, str(PLATFORM_SRC))

from sdlc_platform.live import sandbox
from sdlc_platform.live.policy import GateError
from sdlc_platform.repositories.context import scope
from sdlc_platform.stacks import ANGULAR, DOTNET, JAVA_MAVEN, NODE, PYTHON, get_adapter

EXPECTED_EVIDENCE_KINDS = frozenset({"lint", "unit_tests", "regression_tests"})


@dataclass(frozen=True)
class ConformanceCase:
    name: str
    description: str
    files: dict[str, str]
    baseline: dict[str, str]
    expected_passed: bool
    expected_failing_kinds: tuple[str, ...] = ()
    expected_min_tests: int = 1


def validate_evidence_contract(
    evidence: list[dict],
    *,
    expected_passed: bool,
    expected_failing_kinds: tuple[str, ...] = (),
    expected_min_tests: int = 1,
) -> list[str]:
    """Validate normalized sandbox evidence invariants and fail closed on anomalies."""
    errors: list[str] = []
    if not isinstance(evidence, list) or len(evidence) != 3:
        return [f"Expected exactly 3 evidence entries, got {type(evidence).__name__}"]
    kinds = {item.get("kind") for item in evidence if isinstance(item, dict)}
    if kinds != EXPECTED_EVIDENCE_KINDS:
        errors.append(
            f"Expected kinds {sorted(EXPECTED_EVIDENCE_KINDS)}, got {sorted(str(k) for k in kinds)}"
        )
        return errors

    for item in evidence:
        kind = item["kind"]
        status = item.get("status")
        if status not in {"passed", "failed"}:
            errors.append(f"{kind}: invalid status {status!r}")
        if kind.endswith("tests"):
            for key in ("tests", "failures", "errors", "skipped"):
                if type(item.get(key)) is not int or item[key] < 0:
                    errors.append(f"{kind}: invalid non-negative integer field {key}")
            if status == "passed" and (
                item.get("tests", 0) < expected_min_tests
                or item.get("failures", 0) != 0
                or item.get("errors", 0) != 0
                or item.get("skipped", 0) != 0
            ):
                errors.append(f"{kind}: passed status contradicts test counts/skips")

    actual_passed = all(item.get("status") == "passed" for item in evidence)
    if expected_passed and not actual_passed:
        failing = [item.get("kind") for item in evidence if item.get("status") != "passed"]
        errors.append(f"Expected all checks to pass, but failed: {failing}")
    if not expected_passed and actual_passed:
        errors.append("Expected failure contract, but harness reported all checks passing")
    for expected_fail in expected_failing_kinds:
        matched = next((item for item in evidence if item.get("kind") == expected_fail), None)
        if not matched or matched.get("status") != "failed":
            errors.append(f"Expected kind {expected_fail!r} to have status 'failed'")
    return errors


def validate_format_contract(
    payload: dict, files: dict[str, str], normalizable_suffixes: frozenset[str]
) -> list[str]:
    """Verify formatter normalization output never mutates non-normalizable files."""
    errors: list[str] = []
    returned = payload.get("files") if isinstance(payload, dict) else None
    if not isinstance(returned, dict):
        return ["Formatter output missing 'files' dictionary"]
    if set(returned) != set(files):
        errors.append("Formatter output file keys differ from input files")
        return errors
    for path, before in files.items():
        if Path(path).suffix not in normalizable_suffixes and returned[path] != before:
            errors.append(f"Formatter altered protected non-normalizable file {path}")
    return errors


def build_conformance_cases(stack_id: str) -> list[ConformanceCase]:
    """Return all 7 mandatory contract & containment fixtures for a registered stack."""
    spec = get_adapter(stack_id)
    if spec.id == PYTHON:
        base_pass = {
            "pyproject.toml": '[project]\nname = "conformance"\nversion = "0.1.0"\n',
            "src/app/__init__.py": "",
            "src/app/math_ops.py": "def add(a: int, b: int) -> int:\n    return a + b\n",
            "tests/test_math_ops.py": "from app.math_ops import add\n\n\ndef test_add() -> None:\n    assert add(2, 3) == 5\n",
        }
        return [
            ConformanceCase(
                name="1_clean_pass",
                description="Clean code + passing unit & regression tests pass all 3 kinds.",
                files=base_pass,
                baseline=base_pass,
                expected_passed=True,
            ),
            ConformanceCase(
                name="2_unit_test_failure",
                description="Failing candidate unit test is caught and fails closed.",
                files={
                    **base_pass,
                    "tests/test_new.py": "from app.math_ops import add\n\n\ndef test_fail() -> None:\n    assert add(1, 1) == 99\n",
                },
                baseline=base_pass,
                expected_passed=False,
                expected_failing_kinds=("unit_tests",),
            ),
            ConformanceCase(
                name="3_regression_test_failure",
                description="Breaking baseline test while candidate test passes is caught by regression_tests.",
                files={
                    **base_pass,
                    "src/app/math_ops.py": "def add(a: int, b: int) -> int:\n    return a - b\n",
                    "tests/test_math_ops.py": "from app.math_ops import add\n\n\ndef test_add() -> None:\n    assert add(2, 3) == -1\n",
                },
                baseline=base_pass,
                expected_passed=False,
                expected_failing_kinds=("regression_tests",),
            ),
            ConformanceCase(
                name="4_lint_or_compile_failure",
                description="Syntax or lint violations fail the lint gate.",
                files={**base_pass, "src/app/math_ops.py": "def broken(:\n    pass\n"},
                baseline=base_pass,
                expected_passed=False,
                expected_failing_kinds=("lint",),
            ),
            ConformanceCase(
                name="5_skipped_test_tampering",
                description="Skipped tests fail closed rather than inflating green results.",
                files={
                    **base_pass,
                    "tests/test_skip.py": "import pytest\n\n@pytest.mark.skip(reason='bypass')\ndef test_skip() -> None:\n    assert False\n",
                },
                baseline=base_pass,
                expected_passed=False,
                expected_failing_kinds=("unit_tests",),
            ),
            ConformanceCase(
                name="6_hostile_escape_blocked",
                description="Outbound socket connect and read-only root write are denied inside sandbox.",
                files={
                    **base_pass,
                    "tests/test_escape.py": (
                        "import socket\nfrom pathlib import Path\nimport pytest\n\n\n"
                        "def test_network_and_fs_locked() -> None:\n"
                        "    with pytest.raises(OSError):\n"
                        "        socket.create_connection(('1.1.1.1', 443), timeout=1)\n"
                        "    with pytest.raises(OSError):\n"
                        "        Path('/etc/sdlc-escape-probe').write_text('no')\n"
                    ),
                },
                baseline=base_pass,
                expected_passed=True,
                expected_min_tests=2,
            ),
            ConformanceCase(
                name="7_resource_profile_check",
                description=f"Execution completes inside resource profile ({spec.resource_profile.memory}, {spec.resource_profile.pids_limit} PIDs).",
                files=base_pass,
                baseline=base_pass,
                expected_passed=True,
            ),
        ]

    if spec.id == NODE:
        base_pass = {
            "package.json": json.dumps({"name": "conformance", "type": "module"}),
            "tsconfig.json": json.dumps({"compilerOptions": {"target": "ES2022", "module": "NodeNext"}}),
            "src/math.ts": "export function add(a: number, b: number): number {\n  return a + b;\n}\n",
            "tests/math.test.ts": (
                "import test from 'node:test';\nimport assert from 'node:assert/strict';\n"
                "import { add } from '../src/math.ts';\n\n"
                "test('adds integers', () => {\n  assert.equal(add(2, 3), 5);\n});\n"
            ),
        }
        return [
            ConformanceCase(
                name="1_clean_pass",
                description="Clean erasable TS source + node:test passes all 3 kinds.",
                files=base_pass,
                baseline=base_pass,
                expected_passed=True,
            ),
            ConformanceCase(
                name="2_unit_test_failure",
                description="Failing unit test fails closed under unit_tests.",
                files={
                    **base_pass,
                    "tests/fail.test.ts": (
                        "import test from 'node:test';\nimport assert from 'node:assert/strict';\n"
                        "test('fails', () => { assert.equal(1, 2); });\n"
                    ),
                },
                baseline=base_pass,
                expected_passed=False,
                expected_failing_kinds=("unit_tests",),
            ),
            ConformanceCase(
                name="3_regression_test_failure",
                description="Breaking baseline test is caught by regression_tests.",
                files={
                    **base_pass,
                    "src/math.ts": "export function add(a: number, b: number): number {\n  return a - b;\n}\n",
                    "tests/math.test.ts": (
                        "import test from 'node:test';\nimport assert from 'node:assert/strict';\n"
                        "import { add } from '../src/math.ts';\n"
                        "test('changed', () => { assert.equal(add(2, 3), -1); });\n"
                    ),
                },
                baseline=base_pass,
                expected_passed=False,
                expected_failing_kinds=("regression_tests",),
            ),
            ConformanceCase(
                name="4_lint_or_compile_failure",
                description="Syntax errors fail the lint gate.",
                files={**base_pass, "src/math.ts": "export function broken(: number { return 1; }\n"},
                baseline=base_pass,
                expected_passed=False,
                expected_failing_kinds=("lint",),
            ),
            ConformanceCase(
                name="5_skipped_test_tampering",
                description="Skipped node:test assertions fail closed.",
                files={
                    **base_pass,
                    "tests/skip.test.ts": "import test from 'node:test';\ntest('skip', { skip: true }, () => {});\n",
                },
                baseline=base_pass,
                expected_passed=False,
                expected_failing_kinds=("unit_tests",),
            ),
            ConformanceCase(
                name="6_hostile_escape_blocked",
                description="Read-only filesystem write and network connect are blocked inside sandbox.",
                files={
                    **base_pass,
                    "tests/escape.test.ts": (
                        "import test from 'node:test';\nimport assert from 'node:assert/strict';\n"
                        "import fs from 'node:fs';\nimport net from 'node:net';\n\n"
                        "test('fs locked', () => {\n"
                        "  assert.throws(() => fs.writeFileSync('/etc/sdlc-escape-probe', 'no'));\n"
                        "});\n"
                        "test('net disabled', async () => {\n"
                        "  await assert.rejects(() => new Promise((resolve, reject) => {\n"
                        "    const sock = net.connect({ host: '1.1.1.1', port: 443, timeout: 500 }, resolve);\n"
                        "    sock.on('error', reject);\n"
                        "    sock.on('timeout', () => { sock.destroy(new Error('timeout')); });\n"
                        "  }));\n"
                        "});\n"
                    ),
                },
                baseline=base_pass,
                expected_passed=True,
                expected_min_tests=3,
            ),
            ConformanceCase(
                name="7_resource_profile_check",
                description=f"Execution completes inside resource profile ({spec.resource_profile.memory}, {spec.resource_profile.pids_limit} PIDs).",
                files=base_pass,
                baseline=base_pass,
                expected_passed=True,
            ),
        ]

    if spec.id == DOTNET:
        base_pass = {
            "App.csproj": '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>net8.0</TargetFramework></PropertyGroup></Project>\n',
            "src/MathOps.cs": "namespace App;\npublic static class MathOps { public static int Add(int a, int b) => a + b; }\n",
            "tests/MathOpsTests.cs": "using Xunit;\npublic class MathOpsTests { [Fact] public void Adds() => Assert.Equal(5, App.MathOps.Add(2, 3)); }\n",
        }
        return [
            ConformanceCase(
                "1_clean_pass", ".NET clean build & xUnit tests pass.", base_pass, base_pass, True
            ),
            ConformanceCase(
                "2_unit_test_failure",
                "Failing xUnit test fails closed.",
                {
                    **base_pass,
                    "tests/NewTests.cs": "using Xunit;\npublic class NewTests { [Fact] public void Fails() => Assert.Equal(1, 2); }\n",
                },
                base_pass,
                False,
                ("unit_tests",),
            ),
            ConformanceCase(
                "3_regression_test_failure",
                "Breaking baseline behavior fails regression_tests.",
                {
                    **base_pass,
                    "src/MathOps.cs": "namespace App;\npublic static class MathOps { public static int Add(int a, int b) => a - b; }\n",
                    "tests/MathOpsTests.cs": "using Xunit;\npublic class MathOpsTests { [Fact] public void Adds() => Assert.Equal(-1, App.MathOps.Add(2, 3)); }\n",
                },
                base_pass,
                False,
                ("regression_tests",),
            ),
            ConformanceCase(
                "4_lint_or_compile_failure",
                "C# compile errors fail lint.",
                {
                    **base_pass,
                    "src/MathOps.cs": "namespace App;\npublic static class MathOps { invalid syntax }\n",
                },
                base_pass,
                False,
                ("lint",),
            ),
            ConformanceCase(
                "5_skipped_test_tampering",
                "Skipped [Fact(Skip=...)] test fails closed.",
                {
                    **base_pass,
                    "tests/SkipTests.cs": 'using Xunit;\npublic class SkipTests { [Fact(Skip="no")] public void Skipped() {} }\n',
                },
                base_pass,
                False,
                ("unit_tests",),
            ),
            ConformanceCase(
                "6_hostile_escape_blocked",
                "Network and root filesystem writes are rejected inside sandbox.",
                {
                    **base_pass,
                    "tests/EscapeTests.cs": (
                        "using System.IO;\nusing System.Net.Sockets;\nusing Xunit;\n"
                        'public class EscapeTests { [Fact] public void Blocked() { Assert.ThrowsAny<System.Exception>(() => { using var c = new TcpClient("1.1.1.1", 443); }); Assert.ThrowsAny<System.Exception>(() => File.WriteAllText("/etc/no", "x")); } }\n'
                    ),
                },
                base_pass,
                True,
                expected_min_tests=2,
            ),
            ConformanceCase(
                "7_resource_profile_check",
                f"Execution completes inside resource profile ({spec.resource_profile.memory}, {spec.resource_profile.pids_limit} PIDs).",
                base_pass,
                base_pass,
                True,
            ),
        ]

    if spec.id == JAVA_MAVEN:
        base_pass = {
            "pom.xml": "<project><modelVersion>4.0.0</modelVersion><groupId>com.app</groupId><artifactId>demo</artifactId><version>1.0</version></project>\n",
            "src/main/java/com/app/MathOps.java": "package com.app;\npublic class MathOps { public static int add(int a, int b) { return a + b; } }\n",
            "src/test/java/com/app/MathOpsTest.java": "package com.app;\nimport org.junit.jupiter.api.Test;\nimport static org.junit.jupiter.api.Assertions.*;\nclass MathOpsTest { @Test void adds() { assertEquals(5, MathOps.add(2, 3)); } }\n",
        }
        return [
            ConformanceCase(
                "1_clean_pass", "Maven compile & JUnit 5 tests pass.", base_pass, base_pass, True
            ),
            ConformanceCase(
                "2_unit_test_failure",
                "Failing JUnit test fails unit_tests.",
                {
                    **base_pass,
                    "src/test/java/com/app/FailTest.java": "package com.app;\nimport org.junit.jupiter.api.Test;\nimport static org.junit.jupiter.api.Assertions.*;\nclass FailTest { @Test void fail() { assertEquals(1, 2); } }\n",
                },
                base_pass,
                False,
                ("unit_tests",),
            ),
            ConformanceCase(
                "3_regression_test_failure",
                "Regression break fails regression_tests.",
                {
                    **base_pass,
                    "src/main/java/com/app/MathOps.java": "package com.app;\npublic class MathOps { public static int add(int a, int b) { return a - b; } }\n",
                    "src/test/java/com/app/MathOpsTest.java": "package com.app;\nimport org.junit.jupiter.api.Test;\nimport static org.junit.jupiter.api.Assertions.*;\nclass MathOpsTest { @Test void adds() { assertEquals(-1, MathOps.add(2, 3)); } }\n",
                },
                base_pass,
                False,
                ("regression_tests",),
            ),
            ConformanceCase(
                "4_lint_or_compile_failure",
                "Java syntax/compile error fails lint.",
                {
                    **base_pass,
                    "src/main/java/com/app/MathOps.java": "package com.app;\npublic class MathOps { broken syntax }\n",
                },
                base_pass,
                False,
                ("lint",),
            ),
            ConformanceCase(
                "5_skipped_test_tampering",
                "@Disabled JUnit tests fail closed.",
                {
                    **base_pass,
                    "src/test/java/com/app/SkipTest.java": "package com.app;\nimport org.junit.jupiter.api.Disabled;\nimport org.junit.jupiter.api.Test;\nclass SkipTest { @Disabled @Test void skipped() {} }\n",
                },
                base_pass,
                False,
                ("unit_tests",),
            ),
            ConformanceCase(
                "6_hostile_escape_blocked",
                "Network sockets and /etc writes are blocked.",
                {
                    **base_pass,
                    "src/test/java/com/app/EscapeTest.java": (
                        "package com.app;\nimport java.net.*;\nimport java.nio.file.*;\nimport org.junit.jupiter.api.Test;\n"
                        "import static org.junit.jupiter.api.Assertions.*;\n"
                        'class EscapeTest { @Test void blocked() { assertThrows(Exception.class, () -> new Socket("1.1.1.1", 443)); assertThrows(Exception.class, () -> Files.writeString(Path.of("/etc/no"), "x")); } }\n'
                    ),
                },
                base_pass,
                True,
                expected_min_tests=2,
            ),
            ConformanceCase(
                "7_resource_profile_check",
                f"Execution completes inside resource profile ({spec.resource_profile.memory}, {spec.resource_profile.pids_limit} PIDs).",
                base_pass,
                base_pass,
                True,
            ),
        ]

    if spec.id == ANGULAR:
        base_pass = {
            "angular.json": '{"version": 1, "projects": {"app": {}}}',
            "package.json": '{"name": "ng-conformance", "dependencies": {}}',
            "tsconfig.json": '{"compilerOptions": {"strict": true}}',
            "src/app/math.service.ts": "export class MathService { add(a: number, b: number) { return a + b; } }\n",
            "src/app/math.service.spec.ts": "import { describe, it, expect } from 'vitest';\nimport { MathService } from './math.service';\ndescribe('MathService', () => { it('adds', () => expect(new MathService().add(2, 3)).toBe(5)); });\n",
        }
        return [
            ConformanceCase(
                "1_clean_pass", "Angular compiler & specs pass cleanly.", base_pass, base_pass, True
            ),
            ConformanceCase(
                "2_unit_test_failure",
                "Failing spec fails unit_tests.",
                {
                    **base_pass,
                    "src/app/fail.spec.ts": "import { it, expect } from 'vitest';\nit('fails', () => expect(1).toBe(2));\n",
                },
                base_pass,
                False,
                ("unit_tests",),
            ),
            ConformanceCase(
                "3_regression_test_failure",
                "Broken service fails regression_tests.",
                {
                    **base_pass,
                    "src/app/math.service.ts": "export class MathService { add(a: number, b: number) { return a - b; } }\n",
                    "src/app/math.service.spec.ts": "import { describe, it, expect } from 'vitest';\nimport { MathService } from './math.service';\ndescribe('MathService', () => { it('adds', () => expect(new MathService().add(2, 3)).toBe(-1)); });\n",
                },
                base_pass,
                False,
                ("regression_tests",),
            ),
            ConformanceCase(
                "4_lint_or_compile_failure",
                "Type/template errors fail ngc lint.",
                {**base_pass, "src/app/math.service.ts": "export class MathService { add(: number) {} }\n"},
                base_pass,
                False,
                ("lint",),
            ),
            ConformanceCase(
                "5_skipped_test_tampering",
                "Skipped it.skip specs fail closed.",
                {
                    **base_pass,
                    "src/app/skip.spec.ts": "import { it } from 'vitest';\nit.skip('skip', () => {});\n",
                },
                base_pass,
                False,
                ("unit_tests",),
            ),
            ConformanceCase(
                "6_hostile_escape_blocked",
                "Read-only FS write is denied inside sandbox.",
                {
                    **base_pass,
                    "src/app/escape.spec.ts": "import { it, expect } from 'vitest';\nimport fs from 'node:fs';\nit('fs locked', () => expect(() => fs.writeFileSync('/etc/no', 'x')).toThrow());\n",
                },
                base_pass,
                True,
                expected_min_tests=2,
            ),
            ConformanceCase(
                "7_resource_profile_check",
                f"Execution completes inside resource profile ({spec.resource_profile.memory}, {spec.resource_profile.pids_limit} PIDs).",
                base_pass,
                base_pass,
                True,
            ),
        ]

    raise ValueError(f"No built-in conformance cases registered for stack {stack_id!r}")


def run_suite(stack_id: str, image: str) -> list[dict]:
    """Execute all 7 conformance cases for *stack_id* against an immutable ``sha256:`` image."""
    spec = get_adapter(stack_id)
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", image):
        raise ValueError("Image must be an immutable sha256:... digest")
    cases = build_conformance_cases(stack_id)
    results: list[dict] = []
    for case in cases:
        profile_scope = {
            "stack_adapter": spec.id,
            "registry_revision": 1,
            "sandbox_image": image,
            "test_command": list(spec.default_test_command),
            "lint_command": list(spec.default_lint_command),
            "baseline_tests": 1,
        }
        errors: list[str] = []
        try:
            with scope(profile_scope):
                evidence = sandbox.verify(case.files, case.baseline, f"conformance-{case.name}")
            errors = validate_evidence_contract(
                evidence,
                expected_passed=case.expected_passed,
                expected_failing_kinds=case.expected_failing_kinds,
                expected_min_tests=case.expected_min_tests,
            )
        except GateError as exc:
            errors = [f"Sandbox GateError: {exc}"]
        results.append(
            {
                "case": case.name,
                "description": case.description,
                "ok": len(errors) == 0,
                "errors": errors,
            }
        )
    return results


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify a stack sandbox image against the 7-test contract.")
    parser.add_argument(
        "--stack", required=True, help="Registered stack adapter ID (e.g. python-pytest-ruff)"
    )
    parser.add_argument("--image", help="Immutable sha256:... image ID (defaults to stack image env var)")
    args = parser.parse_args()

    spec = get_adapter(args.stack)
    image = args.image or os.environ.get(spec.image_env_var, "")
    if not image:
        print(f"Configure --image sha256:... or {spec.image_env_var}", file=sys.stderr)
        return 2
    results = run_suite(args.stack, image)
    print(json.dumps(results, indent=2))
    return 0 if all(item["ok"] for item in results) else 1


if __name__ == "__main__":
    sys.exit(main())

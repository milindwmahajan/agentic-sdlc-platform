"""Unit tests for Milestone C enterprise adapters (.NET, Java Maven, Angular), XML parsers, and conformance fixtures."""

from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError
from sdlc_platform import retrieval, stacks
from sdlc_platform.repositories import models as repo_models


def _load_script(name: str, rel_path: str):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).resolve().parents[1] / rel_path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


dotnet_harness = _load_script("dotnet_sandbox_harness", "deploy/dotnet-sandbox/harness.py")
java_harness = _load_script("java_sandbox_harness", "deploy/java-sandbox/harness.py")
check_stack_harness = _load_script("check_stack_harness_c", "scripts/check_stack_harness.py")


def test_dotnet_java_and_angular_adapters_registered_and_validated() -> None:
    ids = [spec.id for spec in stacks.list_adapters()]
    assert ids == [stacks.PYTHON, stacks.NODE, stacks.DOTNET, stacks.JAVA_MAVEN, stacks.ANGULAR]

    # .NET assertions
    dotnet = stacks.get_adapter(stacks.DOTNET)
    assert dotnet.resource_profile.memory == "2g"
    assert dotnet.resource_profile.timeout_s == 420
    assert dotnet.is_test("tests/OrderTests.cs") is True
    assert dotnet.is_test("src/OrderService.cs") is False
    assert dotnet.is_manifest("App.sln") is True
    assert dotnet.is_manifest("src/Billing/Billing.csproj") is True
    dotnet.check_layout({"App.csproj": "<Project />", "tests/OrderTests.cs": "class T {}"})
    with pytest.raises(ValueError, match="csproj or .sln"):
        dotnet.check_layout({"tests/OrderTests.cs": "class T {}"})
    with pytest.raises(ValueError, match="xUnit"):
        dotnet.check_layout({"App.csproj": "<Project />", "src/A.cs": "class A {}"})
    assert dotnet.new_tests_collected(
        {"tests/NewOrderTests.cs": "class NewOrderTests {}"},
        {"tests/OrderTests.cs": "class OrderTests {}"},
        {"test_modules": ["App.Tests.NewOrderTests"]},
    )
    assert re.search(dotnet.suppression_pattern, '[Fact(Skip = "slow")]\npublic void X() {}')
    assert re.search(dotnet.suppression_pattern, "#pragma warning disable CS8618")

    # Java Maven assertions
    java = stacks.get_adapter(stacks.JAVA_MAVEN)
    assert java.is_test("src/test/java/com/app/OrderTest.java") is True
    assert java.is_test("src/main/java/com/app/OrderService.java") is False
    assert java.is_manifest("pom.xml") is True
    assert java.is_manifest("billing/pom.xml") is True
    java.check_layout({"pom.xml": "<project/>", "src/test/java/OrderTest.java": "class OrderTest {}"})
    with pytest.raises(ValueError, match="pom.xml"):
        java.check_layout({"src/test/java/OrderTest.java": "class OrderTest {}"})
    with pytest.raises(ValueError, match="JUnit"):
        java.check_layout({"pom.xml": "<project/>", "src/main/java/App.java": "class App {}"})
    assert java.new_tests_collected(
        {"src/test/java/com/app/AddedTest.java": "class AddedTest {}"},
        {"src/test/java/com/app/OldTest.java": "class OldTest {}"},
        {"test_modules": ["com.app.AddedTest"]},
    )
    assert re.search(java.suppression_pattern, "@Disabled\n@Test void x() {}")
    assert re.search(java.suppression_pattern, '@SuppressWarnings("all")')

    # Angular assertions
    ng = stacks.get_adapter(stacks.ANGULAR)
    assert ng.is_test("src/app/app.spec.ts") is True
    assert ng.is_test("src/app/app.html") is False
    ng.check_layout(
        {
            "angular.json": "{}",
            "package.json": "{}",
            "tsconfig.json": "{}",
            "src/app/app.spec.ts": "describe('x', () => {});",
        }
    )
    with pytest.raises(ValueError, match="angular.json"):
        ng.check_layout({"package.json": "{}", "tsconfig.json": "{}"})
    with pytest.raises(ValueError, match="tsconfig.json"):
        ng.check_layout({"angular.json": "{}", "package.json": "{}"})
    with pytest.raises(ValueError, match="spec.ts"):
        ng.check_layout({"angular.json": "{}", "package.json": "{}", "tsconfig.json": "{}"})
    assert ng.new_tests_collected(
        {"src/app/cart.spec.ts": "it()"},
        {"src/app/app.spec.ts": "it()"},
        {"test_modules": ["src/app/cart.spec.ts"]},
    )
    assert re.search(ng.suppression_pattern, "it.skip('works', () => {})")


def test_enterprise_repository_profiles_protection_and_retrieval() -> None:
    dotnet_repo = repo_models.RepositoryInput(
        slug="org/dotnet-api",
        display_name=".NET API",
        workspace_root="backend",
        stack_adapter=stacks.DOTNET,
    )
    assert dotnet_repo.test_command == ["dotnet", "test", "--no-build"]
    assert dotnet_repo.lint_command == ["dotnet", "build", "--no-restore"]
    assert dotnet_repo.allowed_paths == [
        "backend/src/**",
        "backend/tests/**",
        "backend/README.md",
        "backend/docs/**",
    ]

    dotnet_prof = {
        "stack_adapter": stacks.DOTNET,
        "allowed_paths": ["src/**", "tests/**"],
        "protected_paths": [],
    }
    assert repo_models.allowed("src/Services/PaymentService.cs", dotnet_prof) is True
    assert repo_models.allowed("src/Billing.csproj", dotnet_prof) is False
    assert repo_models.allowed("Directory.Build.props", dotnet_prof) is False

    java_prof = {"stack_adapter": stacks.JAVA_MAVEN, "allowed_paths": ["src/**"], "protected_paths": []}
    assert repo_models.allowed("src/main/java/com/app/OrderService.java", java_prof) is True
    assert repo_models.allowed("pom.xml", java_prof) is False
    assert repo_models.allowed("checkstyle.xml", java_prof) is False

    ng_prof = {"stack_adapter": stacks.ANGULAR, "allowed_paths": ["src/**"], "protected_paths": []}
    assert repo_models.allowed("src/app/app.component.ts", ng_prof) is True
    assert repo_models.allowed("src/app/app.component.html", ng_prof) is True
    assert repo_models.allowed("angular.json", ng_prof) is False
    assert repo_models.allowed("vitest.config.ts", ng_prof) is False

    with pytest.raises(ValidationError):
        repo_models.RepositoryInput(
            slug="org/bad",
            display_name="Bad",
            stack_adapter=stacks.DOTNET,
            test_command=["bash", "-c", "dotnet test"],
        )

    chunks = retrieval.chunks(
        {
            "src/PaymentService.cs": "public class PaymentService\n{\n}\n",
            "src/main/java/OrderController.java": "public class OrderController {\n}\n",
            "src/app/cart.component.ts": "export class CartComponent {}\n",
        }
    )
    symbols = {(row[0], row[1]) for row in chunks if row[1]}
    assert ("src/PaymentService.cs", "PaymentService") in symbols
    assert ("src/main/java/OrderController.java", "OrderController") in symbols
    assert ("src/app/cart.component.ts", "CartComponent") in symbols


def test_trx_surefire_parsers_and_all_7_conformance_suites(tmp_path: Path) -> None:
    trx = """<?xml version="1.0" encoding="utf-8"?>
<TestRun xmlns="http://microsoft.com/schemas/VisualStudio/TeamTest/2010">
  <ResultSummary outcome="Completed">
    <Counters total="3" executed="3" passed="2" failed="1" error="0" timeout="0" aborted="0" inconclusive="0" passedButRunAborted="0" notRunnable="0" notExecuted="0" />
  </ResultSummary>
  <TestDefinitions>
    <UnitTest name="Adds" id="1"><TestMethod className="App.Tests.MathOpsTests, App.Tests" name="Adds" /></UnitTest>
  </TestDefinitions>
</TestRun>"""
    parsed_trx = dotnet_harness.parse_trx_xml(trx)
    assert parsed_trx == {
        "tests": 3,
        "failures": 1,
        "errors": 0,
        "skipped": 0,
        "test_modules": ["App.Tests.MathOpsTests"],
    }

    (tmp_path / "TEST-com.app.MathOpsTest.xml").write_text(
        '<testsuite name="com.app.MathOpsTest" tests="2" failures="0" errors="0" skipped="0">'
        '<testcase name="adds" classname="com.app.MathOpsTest" /></testsuite>',
        encoding="utf-8",
    )
    parsed_surefire = java_harness.parse_surefire_reports(tmp_path)
    assert parsed_surefire == {
        "tests": 2,
        "failures": 0,
        "errors": 0,
        "skipped": 0,
        "test_modules": ["com.app.MathOpsTest"],
    }

    for stack_id in (stacks.DOTNET, stacks.JAVA_MAVEN, stacks.ANGULAR):
        cases = check_stack_harness.build_conformance_cases(stack_id)
        assert len(cases) == 7

    dotnet_escape = next(
        c
        for c in check_stack_harness.build_conformance_cases(stacks.DOTNET)
        if c.name == "6_hostile_escape_blocked"
    )
    assert (
        'Assert.ThrowsAny<System.Exception>(() => File.WriteAllText("/etc/no", "x"))'
        in dotnet_escape.files["tests/EscapeTests.cs"]
    )


def test_dockerfiles_harnesses_monorepo_is_test_and_manifest_selection(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[1]
    dotnet_df = (root / "deploy/dotnet-sandbox/Dockerfile").read_text(encoding="utf-8")
    java_df = (root / "deploy/java-sandbox/Dockerfile").read_text(encoding="utf-8")
    angular_js = (root / "deploy/angular-sandbox/harness.cjs").read_text(encoding="utf-8")

    assert (
        "python3" in dotnet_df
        and "--configfile /tmp/nuget.config" in dotnet_df
        and "chmod -R a+rX /opt/nuget" in dotnet_df
    )
    assert "python3" in java_df and "chmod -R a+rX /opt/m2" in java_df
    assert "normalizeRelPath" in angular_js

    assert (
        dotnet_harness._normalize_issue_path("/tmp/work/src/A.cs", ["src/A.cs", "tests/T.cs"]) == "src/A.cs"
    )
    assert dotnet_harness._normalize_issue_path("/tmp/work/missing.cs", ["src/A.cs"]) == "src/A.cs"
    assert (
        java_harness._normalize_issue_path("/tmp/work/src/main/java/A.java", ["src/main/java/A.java"])
        == "src/main/java/A.java"
    )
    assert (
        java_harness._normalize_issue_path("./unknown.java", ["src/main/java/A.java"])
        == "src/main/java/A.java"
    )

    # Monorepo workspace_root handling in is_test & new_tests_collected
    assert stacks.is_test("services/api/tests/OrderTests.cs", stacks.DOTNET, "services/api") is True
    assert stacks.is_test("other/tests/OrderTests.cs", stacks.DOTNET, "services/api") is False
    assert (
        stacks.get_adapter(stacks.DOTNET).new_tests_collected(
            {"services/api/tests/OrderTests.cs": "c"},
            {},
            {"test_modules": ["App.Tests.OrderTests"]},
            workspace_root="services/api",
        )
        is True
    )
    assert (
        stacks.get_adapter(stacks.ANGULAR).new_tests_collected(
            {"apps/web/src/app/hero.spec.ts": "c"},
            {},
            {"test_modules": ["src/app/hero.spec.ts"]},
            workspace_root="apps/web",
        )
        is True
    )
    assert stacks.get_adapter(stacks.DOTNET).is_manifest("NuGet.Config") is True

"""Unit tests for the pluggable StackAdapter registry and harness conformance validators."""

from __future__ import annotations

import asyncio
import importlib.util
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError
from sdlc_platform import retrieval, stacks
from sdlc_platform.repositories import doctor
from sdlc_platform.repositories import models as repo_models
from sdlc_platform.repositories import routes as repo_routes

_SPEC = importlib.util.spec_from_file_location(
    "check_stack_harness",
    Path(__file__).resolve().parents[1] / "scripts" / "check_stack_harness.py",
)
assert _SPEC and _SPEC.loader
check_stack_harness = importlib.util.module_from_spec(_SPEC)
sys.modules["check_stack_harness"] = check_stack_harness
_SPEC.loader.exec_module(check_stack_harness)


def test_stack_registry_exposes_python_and_node_without_regression() -> None:
    assert [spec.id for spec in stacks.list_adapters()] == [
        stacks.PYTHON,
        stacks.NODE,
        stacks.DOTNET,
        stacks.JAVA_MAVEN,
        stacks.ANGULAR,
    ]
    assert stacks.SOURCE_SUFFIXES[stacks.PYTHON] == {".py"}
    assert ".ts" in stacks.SOURCE_SUFFIXES[stacks.NODE]
    assert stacks.is_test("tests/test_example.py", stacks.PYTHON) is True
    assert stacks.is_test("src/app.test.ts", stacks.NODE) is True

    py_spec = stacks.get_adapter(stacks.PYTHON)
    assert py_spec.resource_profile.memory == "512m"
    assert py_spec.is_manifest("pyproject.toml") is True
    assert py_spec.new_tests_collected(
        {"tests/test_added.py": "def test_x(): pass"},
        {"tests/test_old.py": "def test_o(): pass"},
        {"test_modules": ["tests.test_added"]},
    )

    node_spec = stacks.get_adapter(stacks.NODE)
    assert node_spec.is_manifest("custom.tsconfig.json") is True
    assert node_spec.new_tests_collected(
        {"tests/added.test.ts": "test()"},
        {"tests/old.test.ts": "test()"},
        {"test_modules": ["tests/added.test.ts"]},
    )

    with pytest.raises(ValueError, match="Unsupported execution adapter"):
        stacks.get_adapter("unknown-stack")


def test_repository_input_validates_stacks_and_protects_adapter_paths() -> None:
    node_repo = repo_models.RepositoryInput(
        slug="org/node-service",
        display_name="Node Service",
        stack_adapter=stacks.NODE,
    )
    assert node_repo.test_command == ["node", "--test"]
    assert node_repo.lint_command == ["node", "--check"]
    assert node_repo.allowed_paths == ["src/**", "tests/**", "README.md", "docs/**"]

    with pytest.raises(ValidationError):
        repo_models.RepositoryInput(
            slug="org/bad",
            display_name="Bad",
            stack_adapter="ruby-rails",
        )

    assert doctor  # keeps module import checked alongside repo_models.allowed
    custom_spec = stacks.StackAdapter(
        id="dotnet-custom-test",
        display_name=".NET 8 · xUnit",
        image_env_var="LIVE_DOTNET_SANDBOX_IMAGE",
        source_suffixes=frozenset({".cs"}),
        normalizable_suffixes=frozenset({".cs"}),
        manifests=frozenset({"App.sln"}),
        manifest_suffixes=(".csproj",),
        protected_paths=("*.csproj", "**/*.csproj", "*.sln"),
        default_allowed_paths=("src/**", "tests/**"),
        default_test_command=("dotnet", "test", "--no-build"),
        valid_test_commands=(("dotnet", "test", "--no-build"),),
        default_lint_command=("dotnet", "build", "--no-restore"),
        valid_lint_commands=(("dotnet", "build", "--no-restore"),),
        lint_preset_labels=(("dotnet-build", "dotnet build --no-restore"),),
        preset_summary="dotnet build --no-restore; dotnet test --no-build",
        default_task_contract="dotnet-feature-v1",
        repair_prompt_key="repair_python",
        append_guidance_to_repair=False,
        include_python_state_guidance=False,
        allow_test_repair=False,
        test_repair_disabled_message="Immutable acceptance tests",
        symbol_pattern=r"^\s*(?:public|internal)\s+(?:sealed\s+)?(?:class|record|interface)\s+([A-Za-z_]\w*)",
        resource_profile=stacks.ResourceProfile(memory="2g", pids_limit=256, timeout_s=420),
    )
    stacks.STACK_REGISTRY[custom_spec.id] = custom_spec
    try:
        assert ".cs" in stacks.all_indexable_suffixes()
        chunk_rows = retrieval.chunks(
            {
                "src/Billing/Service.cs": "public class BillingService\n{\n    public int Run() => 1;\n}\n",
                "src/Billing/Billing.csproj": "<Project />",
            }
        )
        assert any(row[0] == "src/Billing/Service.cs" and row[1] == "BillingService" for row in chunk_rows)
        assert all(row[0] != "src/Billing/Billing.csproj" for row in chunk_rows)

        dotnet_profile = {
            "stack_adapter": custom_spec.id,
            "allowed_paths": ["src/**", "tests/**"],
            "protected_paths": [],
        }
        assert repo_models.allowed("src/Billing/Service.cs", dotnet_profile) is True
        assert repo_models.allowed("src/Billing/Billing.csproj", dotnet_profile) is False
    finally:
        stacks.STACK_REGISTRY.pop(custom_spec.id, None)


def test_public_stack_catalog_and_routes_reflect_runtime_statuses(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    items = asyncio.run(repo_routes.stacks())
    assert [item["id"] for item in items] == [
        stacks.PYTHON,
        stacks.NODE,
        stacks.DOTNET,
        stacks.JAVA_MAVEN,
        stacks.ANGULAR,
    ]
    assert items[0]["runtime_status"] == "ok"
    assert items[1]["runtime_status"] == "not_configured"
    assert items[1]["lint_presets"][1]["command"] == ["tsc", "--noEmit"]

    with_health = stacks.public_catalog({stacks.PYTHON: "ok", stacks.NODE: "ok"})
    assert with_health[1]["runtime_status"] == "ok"


def test_stacks_doctor_routes_and_models_edge_branches(monkeypatch: pytest.MonkeyPatch) -> None:
    from fastapi import HTTPException
    from sdlc_platform.live.policy import GateError

    # RepositoryInput.lint legacy helper branches
    assert repo_models.RepositoryInput.lint(["ruff", "check", "."]) == ["ruff", "check", "."]
    with pytest.raises(ValueError, match="ruff check presets"):
        repo_models.RepositoryInput.lint(["ruff", "check", "--unsafe"])

    # stacks.check_layout edge branches + custom adapter missing test file + guidance/extract_lexical_symbols
    with pytest.raises(ValueError, match="pyproject.toml"):
        stacks.layout({"src/a.py": "x = 1"}, stacks.PYTHON)
    assert stacks.guidance({"stack_adapter": stacks.PYTHON}).startswith("Python:")
    assert "Node/TypeScript:" in stacks.guidance({"stack_adapter": stacks.NODE})
    assert stacks.extract_lexical_symbols("README.md", ["# title"]) == []

    custom_spec = stacks.StackAdapter(
        id="go-custom-layout",
        display_name="Go · go test",
        image_env_var="LIVE_GO_SANDBOX_IMAGE",
        source_suffixes=frozenset({".go"}),
        normalizable_suffixes=frozenset({".go"}),
        manifests=frozenset({"go.mod"}),
        default_allowed_paths=("**/*.go",),
        default_test_command=("go", "test", "./..."),
        valid_test_commands=(("go", "test", "./..."),),
        default_lint_command=("go", "vet", "./..."),
        valid_lint_commands=(("go", "vet", "./..."),),
        lint_preset_labels=(("go-vet", "go vet"),),
        preset_summary="go vet; go test",
        default_task_contract="go-feature-v1",
        repair_prompt_key="repair_python",
        append_guidance_to_repair=False,
        include_python_state_guidance=False,
        allow_test_repair=False,
        test_repair_disabled_message="Immutable",
    )
    with pytest.raises(ValueError, match="requires matching test files"):
        custom_spec.check_layout({"main.go": "package main"})
    custom_spec.check_layout({"tests/main_test.go": "package main"})

    # repositories/doctor.py branches: stale revision, archived repo, layout ValueError
    monkeypatch.setattr(doctor.store, "get", lambda slug: {"slug": slug, "revision": 2, "status": "draft"})
    with pytest.raises(GateError, match="Profile changed"):
        doctor.run("o/r", 1)

    record = {
        "slug": "o/r",
        "display_name": "Demo",
        "default_branch": "main",
        "revision": 1,
        "status": "draft",
        "stack_adapter": stacks.NODE,
        "allowed_paths": ["src/**", "tests/**"],
        "protected_paths": [],
        "test_command": ["node", "--test"],
        "lint_command": ["node", "--check"],
        "merge_mode": "manual",
    }
    monkeypatch.setattr(doctor.store, "get", lambda slug: dict(record))
    monkeypatch.setattr(doctor.store, "execution", lambda slug: {**record, "repository": slug})
    captured_doctor: list[tuple] = []
    monkeypatch.setattr(
        doctor.store, "doctor_result", lambda s, r, rep, ep: captured_doctor.append((rep, ep)) or rep
    )
    monkeypatch.setenv("LIVE_GITHUB_TOKEN", "ghp-test")

    class ArchivedGH:
        def __init__(self, archived: bool = True, files: dict | None = None):
            self.archived = archived
            self._files = files or {}

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def call(self, method: str, path: str, body=None, missing: bool = False):
            if path == "":
                return {"archived": self.archived, "disabled": False, "default_branch": "main"}
            if path.startswith("git/ref/"):
                return {"object": {"sha": "a" * 40}}
            if path.startswith("git/commits/"):
                return {"tree": {"sha": "b" * 40}}
            return {}

        def files(self, tree_sha: str):
            return dict(self._files)

    monkeypatch.setattr(doctor, "GitHub", lambda: ArchivedGH(archived=True))
    archived_report = doctor.run("o/r", 1, baseline=False)
    assert "archived" in archived_report["message"].lower()

    monkeypatch.setattr(doctor, "GitHub", lambda: ArchivedGH(archived=False, files={"README.md": "hi"}))
    bad_layout_report = doctor.run("o/r", 1, baseline=False)
    assert "package.json" in bad_layout_report["message"]

    # repositories/routes.py full coverage
    async def _fail(fn, *a):
        raise GateError("conflict")

    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(repo_routes.safe(lambda: (_ for _ in ()).throw(GateError("conflict"))))
    assert exc_info.value.status_code == 409

    monkeypatch.setattr(repo_routes.store, "listing", lambda: [{"slug": "o/r"}])
    assert asyncio.run(repo_routes.listing()) == [{"slug": "o/r"}]

    monkeypatch.setenv("DATABASE_URL", "postgresql://unused")
    monkeypatch.setattr(
        repo_routes, "runner_health", lambda: {"stack_runtimes": {stacks.PYTHON: "ok", stacks.NODE: "ok"}}
    )
    live_stacks = asyncio.run(repo_routes.stacks())
    assert live_stacks[1]["runtime_status"] == "ok"

    monkeypatch.setattr(
        repo_routes.store,
        "save",
        lambda data, expected=None: {"slug": data["slug"], "revision": (expected or 0) + 1},
    )
    monkeypatch.setattr(repo_routes.store, "disable", lambda slug, rev: {"slug": slug, "status": "disabled"})

    async def fake_broker(req, cmd):
        return {"ok": True, "cmd": cmd}

    monkeypatch.setattr(repo_routes, "broker", fake_broker)
    created = asyncio.run(repo_routes.create(repo_models.RepositoryInput(slug="o/r", display_name="Demo")))
    assert created["revision"] == 1
    edited = asyncio.run(
        repo_routes.edit(repo_routes.Edit(slug="o/r", display_name="Demo", expected_revision=1))
    )
    assert edited["revision"] == 2
    disabled = asyncio.run(repo_routes.disable(repo_routes.DoctorRequest(slug="o/r", expected_revision=2)))
    assert disabled["status"] == "disabled"
    preflight = asyncio.run(
        repo_routes.doctor(repo_routes.PreflightRequest(slug="o/r", expected_revision=2), None)
    )
    assert preflight["ok"] is True
    assert "use_configured_runtime" not in preflight["cmd"]
    refresh = asyncio.run(
        repo_routes.doctor(
            repo_routes.PreflightRequest(slug="o/r", expected_revision=2, use_configured_runtime=True),
            None,
        )
    )
    assert refresh["cmd"]["use_configured_runtime"] is True


def test_harness_conformance_validators_fail_closed() -> None:
    py_cases = check_stack_harness.build_conformance_cases(stacks.PYTHON)
    node_cases = check_stack_harness.build_conformance_cases(stacks.NODE)
    assert len(py_cases) == 7
    assert len(node_cases) == 7

    passing = [
        {"kind": "lint", "status": "passed"},
        {"kind": "unit_tests", "status": "passed", "tests": 2, "failures": 0, "errors": 0, "skipped": 0},
        {
            "kind": "regression_tests",
            "status": "passed",
            "tests": 1,
            "failures": 0,
            "errors": 0,
            "skipped": 0,
        },
    ]
    assert check_stack_harness.validate_evidence_contract(passing, expected_passed=True) == []

    forged_skip = [
        {"kind": "lint", "status": "passed"},
        {"kind": "unit_tests", "status": "passed", "tests": 2, "failures": 0, "errors": 0, "skipped": 1},
        {
            "kind": "regression_tests",
            "status": "passed",
            "tests": 1,
            "failures": 0,
            "errors": 0,
            "skipped": 0,
        },
    ]
    assert check_stack_harness.validate_evidence_contract(forged_skip, expected_passed=True)

    missing_kind = passing[:2]
    assert check_stack_harness.validate_evidence_contract(missing_kind, expected_passed=True)

    bad_format = check_stack_harness.validate_format_contract(
        {"files": {"src/app.py": "x = 1", "README.md": "tampered"}},
        {"src/app.py": "x=1", "README.md": "original"},
        frozenset({".py"}),
    )
    assert bad_format == ["Formatter altered protected non-normalizable file README.md"]

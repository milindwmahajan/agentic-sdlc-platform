from copy import deepcopy
from typing import ClassVar

import pytest
from pydantic import ValidationError
from sdlc_platform.live.policy import Changes, GateError, apply_changes, profile
from sdlc_platform.repositories import doctor
from sdlc_platform.repositories.context import current, scope
from sdlc_platform.repositories.models import RepositoryInput, allowed


def data(**extra):
    return {"slug": "team/python-app", "display_name": "Python app", **extra}


@pytest.mark.parametrize(
    "field,value",
    [
        ("test_command", "pytest; curl attacker"),
        ("test_command", ["sh", "-c", "pytest"]),
        ("test_command", ["pytest", "--override-ini", "addopts=--foo"]),
        ("lint_command", ["ruff", "check", ".;cat /etc/passwd"]),
        ("lint_command", ["python", "-c", "print(1)"]),
        ("allowed_paths", ["../outside"]),
        ("allowed_paths", ["/etc/**"]),
        ("allowed_paths", ["**"]),
        ("allowed_paths", ["src/$(id)"]),
        ("slug", "../bad"),
        ("slug", "https://github.com/o/r"),
        ("default_branch", "main; id"),
        ("default_branch", "main..secret"),
        ("stack_adapter", "java"),
        ("merge_mode", "automatic"),
    ],
)
def test_unsafe_configuration_rejected(field, value):
    with pytest.raises(ValidationError):
        RepositoryInput(**data(**{field: value}))


@pytest.mark.parametrize(
    "path",
    [
        ".github/workflows/ci.yml",
        "Dockerfile.prod",
        "compose.yaml",
        "src/secrets.py",
        "src/key.pem",
        "uv.lock",
        "pyproject.toml",
        "tests/conftest.py",
        "usercustomize.py",
    ],
)
def test_mandatory_protection_cannot_be_removed(path):
    assert not allowed(
        path,
        {
            "allowed_paths": ["src/**", "tests/**", "*.py", "*.toml", "*.yaml", "Dockerfile*", "*.lock"],
            "protected_paths": [],
        },
    )


def test_repository_context_is_nested_and_restored():
    old = profile()
    with scope({"repository": "one/app"}):
        assert profile()["repository"] == "one/app"
        with scope({"repository": "two/app"}):
            assert profile()["repository"] == "two/app"
        assert profile()["repository"] == "one/app"
    assert current.get() is None and profile() == old


def test_generic_python_paths_respect_selected_allowlist():
    p = {"registry_revision": 1, "allowed_paths": ["app/**", "tests/test_*.py"], "protected_paths": []}
    with scope(p):
        result = apply_changes(
            {},
            Changes(summary="Add a module", files=[{"path": "app/feature.py", "content": "value = 1\n"}]),
            "implementer",
        )
        assert "app/feature.py" in result
        with pytest.raises(GateError):
            apply_changes(
                {},
                Changes(
                    summary="Wrong repository path",
                    files=[{"path": "src/task_tracker/main.py", "content": "value = 1\n"}],
                ),
                "implementer",
            )


class FakeGitHub:
    denied: ClassVar[set] = set()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def call(self, method, path):
        assert method == "GET", "Doctor must never perform write probes"
        if path in self.denied:
            raise GateError("HTTP 403")
        if path == "":
            return {"default_branch": "main", "archived": False}
        if path.startswith("git/ref/"):
            return {"object": {"sha": "a" * 40}}
        if path.startswith("git/commits/"):
            return {"tree": {"sha": "b" * 40}}
        return []

    def files(self, tree):
        return {
            "pyproject.toml": '[project]\nname="app"',
            "tests/test_app.py": "def test_ok(): assert True",
            "app.py": "value = 1",
        }


@pytest.fixture
def doctor_fixture(monkeypatch):
    item = {**RepositoryInput(**data()).model_dump(), "revision": 1, "status": "draft"}
    monkeypatch.setattr(doctor.store, "get", lambda slug: deepcopy(item))
    monkeypatch.setattr(doctor.store, "execution", lambda slug: {"repository": slug, "baseline_tests": 1})
    monkeypatch.setattr(doctor.store, "doctor_result", lambda slug, rev, report, execution: report)
    monkeypatch.setattr(doctor, "GitHub", FakeGitHub)
    monkeypatch.setattr(doctor, "image_id", lambda: "sha256:" + "c" * 64)
    monkeypatch.setattr(
        doctor,
        "verify",
        lambda *args: [
            {"kind": k, "tests": 2, "status": "passed"} for k in ["lint", "unit_tests", "regression_tests"]
        ],
    )
    monkeypatch.setattr(FakeGitHub, "denied", set())
    return item


def test_optional_permissions_do_not_block_manual_workflow(doctor_fixture, monkeypatch):
    monkeypatch.setattr(
        FakeGitHub,
        "denied",
        {
            "commits/" + "a" * 40 + "/check-runs",
            "commits/" + "a" * 40 + "/status",
            "branches/main/protection",
        },
    )
    result = doctor.run("team/python-app", 1)
    assert result["ready"] and result["model_calls"] == 0
    caps = {c["name"]: c for c in result["capabilities"]}
    assert caps["Contents write"]["status"] == "unverified"
    assert not caps["Issues write"]["required"] and caps["Administration read"]["status"] == "unavailable"


def test_required_read_permission_failure_stops_before_sandbox(doctor_fixture, monkeypatch):
    monkeypatch.setattr(FakeGitHub, "denied", {"pulls?state=open&per_page=1"})
    monkeypatch.setattr(doctor, "verify", lambda *a: pytest.fail("Unreachable repository must not execute"))
    assert not doctor.run("team/python-app", 1)["ready"]


def test_failed_baseline_never_marks_ready(doctor_fixture, monkeypatch):
    monkeypatch.setattr(doctor, "verify", lambda *a: [{"kind": "unit_tests", "status": "failed", "tests": 0}])
    assert not doctor.run("team/python-app", 1)["ready"]


def test_metadata_only_does_not_enable_paid_work(doctor_fixture, monkeypatch):
    monkeypatch.setattr(doctor, "verify", lambda *a: pytest.fail("Baseline not requested"))
    assert not doctor.run("team/python-app", 1, baseline=False)["ready"]


def test_github_metadata_endpoint_has_no_trailing_slash(monkeypatch):
    import httpx
    from sdlc_platform.live.providers import GitHub

    seen = []

    def handler(request):
        seen.append(request.url.path)
        assert request.url.path == "/repos/team/python-app"
        return httpx.Response(200, json={"default_branch": "main"})

    monkeypatch.setenv("LIVE_GITHUB_TOKEN", "fixture-not-a-real-token")
    with scope({"repository": "team/python-app"}), GitHub() as gh:
        gh.client.close()
        gh.client = httpx.Client(base_url="https://api.github.com", transport=httpx.MockTransport(handler))
        assert gh.call("GET", "")["default_branch"] == "main"
    assert seen == ["/repos/team/python-app"]


def test_pilot_specific_acceptance_oracle_never_applies_to_another_repository():
    from sdlc_platform.live.task_contracts import CREATE_TASK_CRITERIA, GENERIC, select_contract

    assert select_contract(CREATE_TASK_CRITERIA, "team/another-python-app") == GENERIC


def test_runtime_refresh_preserves_policy_and_requires_passing_baseline(doctor_fixture, monkeypatch):
    from sdlc_platform.tickets.broker import operation

    old_image, new_image = "sha256:" + "a" * 64, "sha256:" + "b" * 64
    approved = {"sandbox_image": old_image, "max_calls": 7, "max_repairs": 2, "baseline_tests": 1}
    seen = []
    doctor_fixture["status"] = "ready"
    monkeypatch.setattr(doctor.store, "execution", lambda _: approved)
    monkeypatch.setattr(doctor, "image_id", lambda: profile().get("sandbox_image") or new_image)
    monkeypatch.setattr(
        doctor.store, "doctor_result", lambda slug, rev, report, execution: seen.append(execution) or report
    )
    assert doctor.run("team/python-app", 1)["ready"]
    assert seen[-1]["sandbox_image"] == old_image
    request = {
        "action": "repository_doctor",
        "slug": "team/python-app",
        "revision": 1,
        "use_configured_runtime": True,
    }
    assert operation(request)["ready"]
    assert seen[-1]["sandbox_image"] == new_image
    assert seen[-1]["max_calls"] == 7 and seen[-1]["max_repairs"] == 2
    assert approved["sandbox_image"] == old_image
    assert "offline baseline" in operation({**request, "baseline": False})["error"]
    monkeypatch.setattr(doctor, "verify", lambda *a: [{"kind": "unit_tests", "status": "failed"}])
    assert "Offline baseline failed" in operation(request)["error"]
    assert len(seen) == 2


def test_stack_discovery_reads_only_tree_and_preserves_draft(doctor_fixture, monkeypatch):
    import asyncio

    from sdlc_platform.repositories import routes
    from sdlc_platform.tickets import broker

    paths = [
        "pyproject.toml",
        "web/package.json",
        "web/angular.json",
        "service/pom.xml",
        "tools/package.json",
        "src/app.csproj",
        "node_modules/a/package.json",
        "../bad/pom.xml",
        "README.md",
        " x/pyproject.toml",
    ]
    tree = {
        "tree": [{"path": path, "type": "blob"} for path in paths]
        + [{"path": "bad/pom.xml", "type": "blob", "mode": "120000"}]
    }
    original = FakeGitHub.call

    def call(self, method, path):
        assert method == "GET"
        return tree if path.startswith("git/trees/") else original(self, method, path)

    monkeypatch.setattr(FakeGitHub, "call", call)

    async def invoke(request, args):
        return broker.scoped_operation(args)

    monkeypatch.setattr(routes, "broker", invoke)
    result = asyncio.run(
        routes.discover(routes.DoctorRequest(slug=doctor_fixture["slug"], expected_revision=1), None)
    )
    assert result["model_calls"] == 0 and doctor_fixture["status"] == "draft"
    assert {x["workspace_root"]: x["stack_adapter"] for x in result["candidates"]} == {
        "": "python-pytest-ruff",
        "web": "angular-vitest",
        "service": "java-maven-junit",
        "tools": "node-typescript",
        "src": "dotnet-xunit",
    }
    with pytest.raises(GateError, match="changed"):
        doctor.discover(doctor_fixture["slug"], 2)
    with pytest.raises(GateError, match="Incomplete"):
        doctor.detect_stacks({**tree, "truncated": True})


def test_project_agent_preflight(doctor_fixture, monkeypatch):
    from sdlc_platform.live import catalog
    from sdlc_platform.repositories.models import ModelSelection

    doctor_fixture["model_selection"] = dict.fromkeys(ModelSelection.model_fields, "choice")
    options = [{"id": "choice", "provider": "openai", "model": "example", "available": True}]
    monkeypatch.setattr(
        catalog, "model_catalog", lambda: {"roles": list(ModelSelection.model_fields), "options": options}
    )
    assert doctor.run(doctor_fixture["slug"], 1)["ready"]
    options[0]["available"] = False
    assert not doctor.run(doctor_fixture["slug"], 1)["ready"]


@pytest.mark.parametrize("value", [4, 11, False, "5"])
def test_project_limit_rejects_invalid_values(value):
    with pytest.raises(ValidationError):
        RepositoryInput(**data(execution_call_limit=value))


def test_no_auth_means_no_key(monkeypatch):
    from sdlc_platform.live import models

    monkeypatch.setattr(models, "_lookup_secret", lambda name: pytest.fail("credential lookup"))
    assert models.credential("openai_compatible", slot="local", auth_required=False) == ""


def test_named_endpoint_does_not_borrow_global_key(monkeypatch):
    from sdlc_platform.live import models

    monkeypatch.setattr(
        models, "_lookup_secret", lambda name: "global" if name == "LIVE_OPENAI_COMPATIBLE_API_KEY" else ""
    )
    with pytest.raises(GateError, match="LIVE_COMPAT_NEW_API_KEY"):
        models.credential("openai_compatible", slot="new")


def test_dollar_reservations():
    from sdlc_platform.live.spending import reservation
    from sdlc_platform.repositories.models import ModelSelection

    roles = {key: {"provider": "openai", "model": "gpt-4.1"} for key in ModelSelection.model_fields}
    cfg = {"roles": roles, "max_context_bytes": 67232, "max_output_tokens": 10000}
    assert reservation({}, cfg) is None
    p = {"run_budget_cents": 140}
    result = reservation(p, cfg)
    assert result == {
        "limit_cents": 140,
        "required_cents": 140,
        "extra_call_cents": 28,
        "execution_calls": 5,
        "discussion_calls": 0,
    }
    assert reservation({"run_budget_cents": 224, "execution_call_limit": 6}, cfg)["discussion_calls"] == 2
    with pytest.raises(GateError, match="too low"):
        reservation({"run_budget_cents": 139}, cfg)
    with pytest.raises(GateError, match="too low"):
        reservation(p, {**cfg, "max_context_bytes": 200000})
    roles["planner"] = {"provider": "openai_compatible", "model": "local"}
    with pytest.raises(GateError, match="priced"):
        reservation(p, cfg)
    with pytest.raises(ValidationError):
        RepositoryInput(**data(run_budget_cents=0))

from copy import deepcopy

import pytest
from sdlc_platform.live.baseline import enforce_baseline_evidence, validate_tree_changes
from sdlc_platform.live.policy import GateError
from sdlc_platform.live.providers import GitHub


def tree(files):
    return {"tree": [{"path": p, "sha": sha, "mode": "100644", "type": "blob"} for p, sha in files.items()]}


@pytest.fixture
def starter():
    return {
        "src/task_tracker/main.py": "source",
        "tests/test_health.py": "tests",
        "pyproject.toml": "manifest",
        "uv.lock": "lock",
        "Dockerfile": "docker",
        "compose.yaml": "compose",
        ".github/workflows/ci.yml": "ci",
    }


def test_ordinary_merge_and_added_tests_are_eligible(starter):
    latest = {
        **starter,
        "src/task_tracker/main.py": "new-source",
        "tests/test_version.py": "new-test",
        "README.md": "new-doc",
    }
    validate_tree_changes(tree(starter), tree(latest))


@pytest.mark.parametrize(
    "path",
    [
        "pyproject.toml",
        "uv.lock",
        "Dockerfile",
        "compose.yaml",
        ".github/workflows/ci.yml",
        "tests/test_health.py",
        "tests/conftest.py",
        "src/task_tracker/sitecustomize.py",
        "pytest.ini",
    ],
)
def test_execution_policy_changes_require_review(starter, path):
    with pytest.raises(GateError, match="operator review"):
        validate_tree_changes(tree(starter), tree({**starter, path: "changed"}))


def test_deleted_original_tests_and_symlinks_and_truncated_tree_are_rejected(starter):
    deleted = {p: s for p, s in starter.items() if p != "tests/test_health.py"}
    with pytest.raises(GateError):
        validate_tree_changes(tree(starter), tree(deleted))
    linked = tree({**starter, "src/task_tracker/new.py": "link"})
    linked["tree"][-1]["mode"] = "120000"
    with pytest.raises(GateError):
        validate_tree_changes(tree(starter), linked)
    with pytest.raises(GateError):
        validate_tree_changes(tree(starter), {"truncated": True, "tree": []})


def test_latest_main_snapshot_and_concurrent_merge_fence(monkeypatch, starter):
    from sdlc_platform.live import providers

    monkeypatch.setattr(
        providers,
        "profile",
        lambda: {"branch": "main", "baseline_mode": "latest_validated", "policy_tree": "policy"},
    )
    gh = GitHub.__new__(GitHub)
    head = ["first"]
    calls = []

    def call(method, path):
        calls.append((method, path))
        if path == "git/ref/heads/main":
            return {"object": {"sha": head[0]}}
        if path.startswith("git/commits/"):
            return {"sha": head[0], "tree": {"sha": "latest-tree"}}
        return tree(starter if "policy?" in path else {**starter, "tests/test_new.py": "new"})

    gh.call = call
    base = gh.base()
    assert base == {"sha": "first", "tree": "latest-tree"}
    gh.fresh({"base": base})
    head[0] = "second"
    with pytest.raises(GateError, match="Base changed"):
        gh.fresh({"base": base})
    assert all(method == "GET" for method, _ in calls)


def test_candidate_cannot_reduce_expanded_current_main_regression_suite():
    baseline = [
        {
            "kind": "regression_tests",
            "tests": 12,
            "test_modules": ["test_health", "test_version", "test_tasks"],
        }
    ]
    good = [{**baseline[0], "status": "passed"}]
    enforce_baseline_evidence(good, baseline)
    assert good[0]["status"] == "passed"
    for change in ({"tests": 4}, {"test_modules": ["test_health"]}):
        bad = deepcopy(good)
        bad[0].update(change)
        enforce_baseline_evidence(bad, baseline)
        assert bad[0]["status"] == "failed"


def test_regression_workspace_preserves_layout_and_uses_candidate_docs():
    from sdlc_platform.live.sandbox import regression_files

    baseline = {
        "README.md": "old",
        "src/task_tracker/main.py": "old code",
        "tests/test_version.py": "original test",
        "tests/data/example.json": "fixture",
    }
    candidate = {
        **baseline,
        "README.md": "new",
        "src/task_tracker/main.py": "new code",
        "tests/test_version.py": "tampered",
        "tests/test_new.py": "new test",
    }
    result = regression_files(candidate, baseline)
    assert result["README.md"] == "new"
    assert result["src/task_tracker/main.py"] == "new code"
    assert result["tests/test_version.py"] == "original test"
    assert result["tests/data/example.json"] == "fixture"
    assert "tests/test_new.py" not in result


@pytest.mark.parametrize("failure", ["manifest", "baseline", "concurrent_merge"])
def test_prepare_stops_before_generation_on_invalid_baseline(monkeypatch, failure):
    import hashlib

    from sdlc_platform.live import activities

    files = {"pyproject.toml": "locked"} if failure != "manifest" else {}
    monkeypatch.setattr(activities, "configuration", dict)
    monkeypatch.setattr(activities, "validate_run_configuration", lambda _: None)
    monkeypatch.setattr(activities, "validate_model_access", lambda _: None)
    monkeypatch.setattr(activities, "image_id", lambda: "image")
    monkeypatch.setattr(
        activities,
        "profile",
        lambda: {"manifest_hashes": {"pyproject.toml": hashlib.sha256(b"locked").hexdigest()}},
    )
    monkeypatch.setattr(
        activities,
        "verify",
        lambda *args: [{"kind": "unit_tests", "status": "failed" if failure == "baseline" else "passed"}],
    )

    class Repo:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def base(self):
            return {"sha": "initial", "tree": "tree"}

        def files(self, tree):
            return files

        def fresh(self, context):
            if failure == "concurrent_merge":
                raise GateError("Base changed")

    class NeverGenerate:
        def complete(self, *args):
            pytest.fail("No generation allowed for invalid or stale baseline")

    monkeypatch.setattr(activities, "GitHub", Repo)
    monkeypatch.setattr(activities, "Model", NeverGenerate)
    with pytest.raises(GateError):
        activities.live_prepare.__wrapped__({"requirement": "New feature", "criteria": ["Expected behavior"]})

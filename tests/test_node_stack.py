from copy import deepcopy

import pytest
from pydantic import ValidationError
from sdlc_platform import retrieval
from sdlc_platform.live.policy import Changes, GateError, apply_changes, new_tests_collected
from sdlc_platform.live.sandbox import regression_files
from sdlc_platform.repositories.context import scope
from sdlc_platform.repositories.models import RepositoryInput, allowed
from sdlc_platform.stacks import NODE, commands, is_test, layout


def node_profile():
    return {
        **RepositoryInput(slug="team/node-app", display_name="Node app", stack_adapter=NODE).model_dump(),
        "registry_revision": 1,
        "repository": "team/node-app",
    }


def test_node_presets_and_legacy_defaults():
    p = node_profile()
    assert p["test_command"] == ["node", "--test"] and p["lint_command"] == ["node", "--check"]
    assert RepositoryInput(slug="team/python", display_name="Python").test_command == ["pytest", "tests"]
    commands(NODE, ["node", "--test"], ["tsc", "--noEmit"])


@pytest.mark.parametrize(
    "test,lint",
    [
        (["npm", "test"], ["node", "--check"]),
        (["sh", "-c", "node --test"], ["node", "--check"]),
        (["node", "--test", "--import", "evil.js"], ["node", "--check"]),
        (["node", "--test"], ["npx", "tsc", "--noEmit"]),
        (["node", "--test"], ["tsc", "--noEmit;id"]),
        (["node", "--test"], ["node", "--eval", "process.exit(0)"]),
        (["pytest", "tests"], ["ruff", "check", "."]),
    ],
)
def test_node_rejects_shell_scripts_and_cross_stack_commands(test, lint):
    with pytest.raises(ValidationError):
        RepositoryInput(
            slug="team/node", display_name="Node", stack_adapter=NODE, test_command=test, lint_command=lint
        )


@pytest.mark.parametrize(
    "path",
    [
        "package.json",
        "package-lock.json",
        "pnpm-lock.yaml",
        "yarn.lock",
        "src/package.json",
        "tsconfig.json",
        "src/tsconfig.json",
        "vitest.config.ts",
        ".github/workflows/ci.yml",
        "Dockerfile",
        "compose.yaml",
        "src/secret.ts",
    ],
)
def test_node_protected_paths(path):
    p = node_profile()
    p["allowed_paths"] = [path] if not path.startswith(".") else ["src/**"]
    assert not allowed(path, p)


@pytest.mark.parametrize(
    "path", ["src/math.test.ts", "src/math.spec.js", "tests/acceptance.test.ts", "tests/legacy.js"]
)
def test_node_tests_are_discovered_and_baseline_is_immutable(path):
    p = node_profile()
    assert is_test(path, NODE)
    with scope(p):
        changes = Changes(summary="tests", files=[{"path": path, "content": 'test("works",()=>{});'}])
        result = apply_changes({}, changes, "tester")
        assert path in result
        with pytest.raises(GateError):
            apply_changes({path: "old"}, changes, "tester")
        assert regression_files(
            {path: "new", "src/math.ts": "newsource"}, {path: "old", "src/math.ts": "oldsource"}
        ) == {path: "old", "src/math.ts": "newsource"}
        assert new_tests_collected(result, {}, [{"kind": "unit_tests", "test_modules": [path]}])
        assert not new_tests_collected(result, {}, [{"kind": "unit_tests", "test_modules": []}])


def test_test_author_cannot_modify_node_source():
    with scope(node_profile()), pytest.raises(GateError):
        apply_changes(
            {},
            Changes(summary="wrong role", files=[{"path": "src/app.ts", "content": "export const x=1;"}]),
            "tester",
        )


@pytest.mark.parametrize(
    "files",
    [
        {"tests/a.test.js": ""},
        {"package.json": "[]", "tests/a.test.js": ""},
        {"package.json": "{}", "src/a.ts": "", "tests/a.test.ts": ""},
        {"package.json": "{}", "src/a.js": ""},
    ],
)
def test_node_layout_fails_before_paid_calls(files):
    with pytest.raises(ValueError):
        layout(files, NODE)


def test_layout_and_commit_context_cover_node_exports():
    files = {
        "package.json": "{}",
        "tsconfig.json": "{}",
        "src/app.ts": "export function add(a: number,b: number) {return a+b;}",
        "src/view.tsx": "export const View = () => <div/>;",
        "tests/app.test.ts": "// fixture",
    }
    layout(files, NODE)
    records = retrieval.chunks(files)
    assert any(r[0] == "src/app.ts" and r[1] == "add" for r in records)
    assert any(r[0] == "src/view.tsx" and r[1] == "View" for r in records)
    changed = deepcopy(files)
    changed["src/app.ts"] += "\n// new commit"
    assert retrieval.chunks(changed) != records


def test_latest_main_accepts_node_source_but_not_modified_existing_tests_or_manifests():
    from sdlc_platform.live.baseline import validate_tree_changes

    def tree(paths):
        return {
            "tree": [{"path": p, "type": "blob", "mode": "100644", "sha": sha} for p, sha in paths.items()]
        }

    before = {"src/app.ts": "a", "src/app.test.ts": "b", "package.json": "c"}
    with scope(node_profile()):
        validate_tree_changes(tree(before), tree({**before, "src/app.ts": "d", "tests/new.test.ts": "e"}))
        for path in ["src/app.test.ts", "package.json"]:
            with pytest.raises(GateError):
                validate_tree_changes(tree(before), tree({**before, path: "changed"}))


def test_github_reads_node_manifests_without_granting_edit_access():
    import base64

    from sdlc_platform.live.providers import GitHub

    contents = {
        "package.json": "{}",
        "package-lock.json": "{}",
        "pnpm-lock.yaml": "lockfileVersion: 9",
        "tsconfig.json": "{}",
        "src/app.ts": "export const value=1;",
    }
    gh = GitHub.__new__(GitHub)

    def call(method, path):
        if path.startswith("git/trees/"):
            return {"tree": [{"path": p, "type": "blob", "mode": "100644", "sha": p} for p in contents]}
        return {"content": base64.b64encode(contents[path.removeprefix("git/blobs/")].encode()).decode()}

    gh.call = call
    with scope(node_profile()):
        assert gh.files("tree") == contents

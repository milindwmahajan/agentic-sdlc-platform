"""Static, read-only observations for repair; never execute candidate code."""

import ast
import re
from collections import Counter

REPAIR_TEST_CHECKS = frozenset({"unit_tests", "regression_tests"})


def reported_test_failures(summary):
    """Read pytest's short test summary as data. Never use it as a shell argument."""
    return list(
        dict.fromkeys(
            (outcome, target.split(" - ", 1)[0].strip())
            for outcome, target in re.findall(r"(?m)^(FAILED|ERROR)[ \t]+([^\r\n]+)", summary)
            if ".py" in target.split(" - ", 1)[0]
        )
    )


def stalled_repair(before, after, original, current):
    """Prove a repeated failure on unchanged inputs before cutting a repair short."""
    if not before or len(before) != len(after):
        return False
    if all(f.get("code") and f.get("path") in original for f in (*before, *after)):

        def lint_key(finding):
            return finding["path"], finding["code"], finding.get("line"), finding.get("column")

        return Counter(map(lint_key, before)) == Counter(map(lint_key, after)) and all(
            original[f["path"]] == current.get(f["path"]) for f in before
        )
    if original != current:
        return False

    def test_keys(failures):
        keys = set()
        for failure in failures:
            kind = failure.get("kind")
            tests = reported_test_failures(failure.get("summary", ""))
            if kind not in REPAIR_TEST_CHECKS or not tests:
                return None
            counts = tuple(failure.get(key) for key in ("tests", "failures", "errors", "skipped"))
            keys.update((kind, counts, outcome, node) for outcome, node in tests)
        return keys

    before_keys = test_keys(before)
    return bool(before_keys and before_keys == test_keys(after))


def candidate_hazards(files):
    trees = {}
    for path, source in files.items():
        if path.endswith(".py"):
            try:
                trees[path] = ast.parse(source)
            except SyntaxError:
                continue  # Syntax errors already have sandbox diagnostics.
    imports = {}
    for path, tree in trees.items():
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                for alias in node.names:
                    imports.setdefault((node.module, alias.name), set()).add(path)
    findings = []
    seen = set()
    for path, tree in trees.items():
        module = path.removeprefix("src/").removesuffix(".py").replace("/", ".")
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                globals_used = {
                    name for child in ast.walk(node) if isinstance(child, ast.Global) for name in child.names
                }
                for child in ast.walk(node):
                    if isinstance(child, ast.Assign):
                        for target in child.targets:
                            if (
                                isinstance(target, ast.Name)
                                and target.id in globals_used
                                and (module, target.id) in imports
                                and (path, target.id) not in seen
                            ):
                                seen.add((path, target.id))
                                findings.append(
                                    {
                                        "code": "rebound-imported-state",
                                        "path": path,
                                        "line": child.lineno,
                                        "guidance": f"{target.id} is reassigned by this function but other modules "
                                        "imported the previous object. Adding a lock does not update those references. "
                                        "For a reset, clear the existing collection under the same lock, or consistently "
                                        "access state through the owning module/app instance. Preserve isolation and "
                                        "capacity assertions; do not add unrelated routes.",
                                        "referencing_files": sorted(imports[(module, target.id)]),
                                    }
                                )
            if (
                path.startswith("tests/")
                and isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and any(0xD800 <= ord(char) <= 0xDFFF for char in node.value)
            ):
                findings.append(
                    {
                        "code": "surrogate-test-literal",
                        "path": path,
                        "line": node.lineno,
                        "guidance": "This Python literal contains surrogate code points. A UTF-16 surrogate "
                        "pair is two Python characters, not one emoji. For valid emoji boundary tests use an "
                        "actual Unicode scalar or an eight-digit Python escape (for example U+0001F680). "
                        "Keep 120 accepted/121 rejected code-point assertions; do not weaken them. If this is "
                        "intentionally malformed input, explicitly test rejection rather than treating it as valid.",
                    }
                )
    return findings[:20]


STATE_FIXTURE_GUIDANCE = (
    "Starlette state uses dynamic attributes. pytest monkeypatch or mock.patch on app.state "
    "can delete the shared store on teardown. Save the original store in the fixture, "
    "assign a fresh store directly and restore the original in a finally block around yield. "
    "Do not change application state handling to fix fixture cleanup."
)


def state_fixture_issues(files, baseline):
    """Identify direct dynamic attribute patches in new FastAPI tests only."""
    if not any("FastAPI(" in text for path, text in baseline.items() if path.endswith(".py")):
        return []
    issues = []
    for path, text in files.items():
        if path in baseline or not path.endswith(".py") or not path.split("/")[-1].startswith("test_"):
            continue
        try:
            tree = ast.parse(text)
        except SyntaxError:
            continue  # sandbox formatter reports syntax errors
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in {"setattr", "delattr", "object"}
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id in {"monkeypatch", "patch"}
                and node.args
                and isinstance(node.args[0], ast.Attribute)
                and node.args[0].attr == "state"
                and isinstance(node.args[0].value, ast.Name)
                and node.args[0].value.id == "app"
            ):
                issues.append(
                    {
                        "path": path,
                        "line": node.lineno,
                        "column": node.col_offset + 1,
                        "code": "STATE-FIXTURE",
                        "summary": STATE_FIXTURE_GUIDANCE,
                    }
                )
    return issues

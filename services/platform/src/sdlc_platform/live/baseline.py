"""Latest-main eligibility without automatically approving execution-policy changes."""

import re
from pathlib import PurePosixPath

from ..stacks import SOURCE_SUFFIXES, adapter, is_test
from .policy import GateError, profile, safe_path


def validate_tree_changes(approved, current):
    def entries(tree):
        if tree.get("truncated") or len(tree.get("tree", [])) > 150:
            raise GateError("Repository exceeds pilot tree size limit")
        return {e["path"]: (e["type"], e["mode"], e["sha"]) for e in tree["tree"] if e["type"] != "tree"}

    before, after = entries(approved), entries(current)
    for path in before.keys() | after.keys():
        if before.get(path) == after.get(path):
            continue
        source = bool(re.fullmatch(r"src/task_tracker/[a-zA-Z0-9_/]+\.py", path))
        new_test = path not in before and bool(re.fullmatch(r"tests/test_[a-z0-9_]+\.py", path))
        doc = path == "README.md" or bool(re.fullmatch(r"docs/[a-zA-Z0-9_/-]+\.md", path))
        if profile().get("registry_revision"):
            from ..repositories.models import allowed

            stack = adapter(profile())
            source = (
                not is_test(path, stack)
                and PurePosixPath(path).suffix in SOURCE_SUFFIXES[stack]
                and allowed(path, profile())
            )
            new_test = path not in before and is_test(path, stack)
            doc = path.endswith(".md") and allowed(path, profile())
            new_test = new_test and allowed(path, profile())
        if (
            not safe_path(path)
            or not (source or new_test or doc)
            or path.rsplit("/", 1)[-1] in {"conftest.py", "sitecustomize.py", "usercustomize.py"}
            or (path in after and after[path][:2] != ("blob", "100644"))
        ):
            raise GateError(
                f"Main changes protected policy or baseline files: {path}; operator review required"
            )


def enforce_baseline_evidence(evidence, baseline):
    """Preserve the observed current-main test floor, not merely the starter count."""
    expected = {item["kind"]: item for item in baseline if item["kind"].endswith("tests")}
    for item in evidence:
        original = expected.get(item["kind"])
        if original and (
            item.get("tests", 0) < original.get("tests", 0)
            or not set(original.get("test_modules", [])) <= set(item.get("test_modules", []))
        ):
            item["status"] = "failed"
            item["summary"] = (
                item.get("summary", "") + "\nCurrent-main baseline tests disappeared from collection."
            )

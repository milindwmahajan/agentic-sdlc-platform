"""Read-only capability probes and offline baseline; never invokes a model or a write probe."""

import hashlib
from datetime import UTC, datetime
from urllib.parse import quote

from ..live.policy import GateError
from ..live.providers import GitHub
from ..live.sandbox import image_id, verify
from ..live.staging import scoped_path
from ..stacks import get_adapter, layout
from . import store
from .context import scope
from .models import RepositoryInput


def probe(gh, path):
    try:
        gh.call("GET", path)
        return "verified"
    except GateError:
        return "unavailable"


def run(slug, revision, baseline=True, *, use_configured_runtime=False):
    item = store.get(slug)
    if item["revision"] != revision or item["status"] == "disabled":
        raise GateError("Profile changed or disabled; reload before preflight")
    if use_configured_runtime and not baseline:
        raise GateError("Changing the approved sandbox requires offline baseline verification")
    RepositoryInput.model_validate({k: item[k] for k in RepositoryInput.model_fields if k in item})
    report = {
        "ready": False,
        "checked_at": datetime.now(UTC).isoformat(),
        "capabilities": [],
        "checks": [],
        "model_calls": 0,
    }
    execution = None
    try:
        if item.get("model_selection"):
            from ..live.catalog import model_catalog, resolve_selection

            resolve_selection(item["model_selection"], model_catalog(), {})
            report["checks"].append({"name": "Project model availability", "status": "passed"})
        approved = store.execution(slug)
        runtime_profile = (
            {k: v for k, v in approved.items() if k != "sandbox_image"}
            if use_configured_runtime
            else approved
        )
        with scope(runtime_profile):
            with GitHub() as gh:
                info = gh.call("GET", "")
                if info.get("archived") or info.get("disabled"):
                    raise GateError("Repository is archived or disabled")
                ref = gh.call("GET", "git/ref/heads/" + quote(item["default_branch"], safe="/"))
                head = ref["object"]["sha"]
                commit = gh.call("GET", "git/commits/" + head)
                tree = commit["tree"]["sha"]
                report.update(head_sha=head, detected_default_branch=info.get("default_branch"))
                files = gh.files(tree)
                report["capabilities"] = [
                    {"name": "Contents read", "required": True, "status": "verified"},
                    {
                        "name": "Contents write",
                        "required": True,
                        "status": "unverified",
                        "message": "Required to publish code. Read-only probes cannot prove token write scope; no write probe is performed.",
                    },
                    {
                        "name": "Pull Requests read",
                        "required": True,
                        "status": probe(gh, "pulls?state=open&per_page=1"),
                    },
                    {
                        "name": "Pull Requests write",
                        "required": True,
                        "status": "unverified",
                        "message": "Required to open PRs. Verify this fine-grained token permission in GitHub.",
                    },
                    {
                        "name": "Issues read",
                        "required": True,
                        "status": probe(gh, "issues?state=open&per_page=1"),
                    },
                    {
                        "name": "Issues write",
                        "required": False,
                        "status": "unverified",
                        "message": "Optional: publishing backlog tickets. Direct handoff does not need it.",
                    },
                    {
                        "name": "Checks read",
                        "required": False,
                        "status": probe(gh, f"commits/{head}/check-runs"),
                    },
                    {
                        "name": "Statuses read",
                        "required": False,
                        "status": probe(gh, f"commits/{head}/status"),
                    },
                    {
                        "name": "Administration read",
                        "required": False,
                        "status": probe(
                            gh, "branches/" + quote(item["default_branch"], safe="") + "/protection"
                        ),
                    },
                ]
                if any(c["required"] and c["status"] == "unavailable" for c in report["capabilities"]):
                    raise GateError(
                        "Required read capability is unavailable. Check repository access and token permissions."
                    )
                workspace_root = item.get("workspace_root", "")
                scoped_files = {
                    rel: content
                    for p, content in files.items()
                    if (rel := scoped_path(p, workspace_root)) is not None
                }
                try:
                    layout(scoped_files, item["stack_adapter"])
                except ValueError as exc:
                    raise GateError(str(exc)) from None
                report["checks"].append({"name": "Repository layout and command policy", "status": "passed"})
                adapter_spec = get_adapter(item["stack_adapter"])
                execution = {
                    **approved,
                    "policy_tree": tree,
                    "baseline_mode": "latest_validated",
                    "manifest_hashes": {
                        p: hashlib.sha256(v.encode()).hexdigest()
                        for p, v in files.items()
                        if (rel := scoped_path(p, workspace_root)) is not None
                        and adapter_spec.is_manifest(rel)
                    },
                    "baseline_tests": 1,
                    "sandbox_image": image_id(),
                }
            if not baseline:
                raise GateError("Metadata checked. Run the isolated baseline before enabling paid work.")
            with scope(execution):
                evidence = verify(files, files, head)
            report["baseline"] = evidence
            if not evidence or any(e["status"] != "passed" for e in evidence):
                raise GateError(
                    "Offline baseline failed. Check test/lint output and installed runtime dependencies; no paid work started."
                )
            report["ready"] = True
            report["message"] = (
                "Baseline passed. Manual merge only. Contents/Pull Requests write permissions remain unverified until an authorized publication."
            )
            execution["baseline_tests"] = next(e["tests"] for e in evidence if e["kind"] == "unit_tests")
            for key in (
                "registry_revision",
                "registry_status",
                "allowed_paths",
                "protected_paths",
                "test_command",
                "lint_command",
            ):
                execution.pop(key, None)
    except (GateError, UnicodeError, ValueError) as exc:
        report["message"] = (
            str(exc) if isinstance(exc, GateError) else "Repository data did not pass validation"
        )
        report["checks"].append({"name": "Preflight", "status": "failed", "message": report["message"]})
    if use_configured_runtime and not report["ready"]:
        raise GateError(report["message"])
    return store.doctor_result(slug, revision, report, execution if report["ready"] else None)


def detect_stacks(tree):
    """Suggest workspace roots from Git metadata only. No repository code is run."""
    from ..live.staging import MAX_STAGE_FILES, is_excluded, normalize_workspace_root
    from ..stacks import ANGULAR, DOTNET, JAVA_MAVEN, NODE, PYTHON

    if tree.get("truncated") or len(tree["tree"]) > MAX_STAGE_FILES:
        raise GateError("Incomplete or oversized repository tree. Select a workspace manually.")
    markers = {
        "pyproject.toml": PYTHON,
        "package.json": NODE,
        "angular.json": ANGULAR,
        "pom.xml": JAVA_MAVEN,
    }
    found = {}
    for entry in tree["tree"]:
        path = entry["path"]
        if entry["type"] != "blob" or entry.get("mode") == "120000" or is_excluded(path):
            continue
        root, _, name = path.rpartition("/")
        stack = DOTNET if name.endswith((".csproj", ".sln")) else markers.get(name)
        if not stack:
            continue
        try:
            if normalize_workspace_root(root) != root:
                continue
        except ValueError:
            continue
        found.setdefault((root, stack), []).append(name)
    return [
        {"workspace_root": root, "stack_adapter": stack, "markers": sorted(names)[:5]}
        for (root, stack), names in sorted(found.items())
        if stack != NODE or (root, ANGULAR) not in found
    ]


def discover(slug, revision):
    item = store.get(slug)
    if item["revision"] != revision or item["status"] == "disabled":
        raise GateError("Repository changed or disabled. Reload before scanning.")
    with scope(store.execution(slug)), GitHub() as gh:
        ref = gh.call("GET", "git/ref/heads/" + quote(item["default_branch"], safe="/"))
        head = ref["object"]["sha"]
        tree = gh.call("GET", "git/commits/" + head)["tree"]["sha"]
        choices = detect_stacks(gh.call("GET", f"git/trees/{tree}?recursive=1"))
    return {"head_sha": head, "candidates": choices, "model_calls": 0}

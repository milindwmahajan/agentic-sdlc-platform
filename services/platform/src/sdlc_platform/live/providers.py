"""Credential-bearing adapters. Generated code never runs in this process."""

import base64
import os
import re
from urllib.parse import urlencode

import httpx

from . import diagnostics
from .baseline import validate_tree_changes
from .policy import GateError, content_digest, profile


class GitHub:
    def __init__(self):
        self.repo = profile()["repository"]
        token = os.environ.get("LIVE_GITHUB_TOKEN", "")
        if not token:
            raise GateError("Configure LIVE_GITHUB_TOKEN locally before running")
        self.client = httpx.Client(
            base_url="https://api.github.com",
            timeout=40,
            follow_redirects=False,
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
            },
        )

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.client.close()

    def call(self, method: str, path: str, body=None, missing=False):
        response = self.client.request(
            method, f"/repos/{self.repo}" + ("/" + path if path else ""), json=body
        )
        diagnostics.emit(
            "github_http_completed",
            status_code=response.status_code,
            request_id=diagnostics.identifier(response.headers.get("x-github-request-id")),
        )
        if missing and response.status_code == 404:
            return None
        if response.is_error or response.is_redirect:
            # Never put provider response bodies, request headers, or tokens in history/logs.
            raise GateError(f"GitHub {method} operation failed (HTTP {response.status_code})")
        return response.json()

    def issue(self, number: int) -> dict:
        issue = self.call("GET", f"issues/{number}")
        if issue.get("pull_request") or issue["state"] != "open":
            raise GateError("Select an open issue, not a pull request")
        result = {"number": number, "title": issue["title"], "body": issue.get("body") or ""}
        if len(result["body"]) > 16000:
            raise GateError("Issue exceeds the pilot requirement size limit")
        return {**result, "digest": content_digest(result), "url": issue["html_url"]}

    def base(self) -> dict:
        p = profile()
        ref = self.call("GET", f"git/ref/heads/{p['branch']}")
        commit = self.call("GET", "git/commits/" + ref["object"]["sha"])
        mode = p.get("baseline_mode", "pinned")
        if mode == "latest_validated":
            if commit["tree"]["sha"] != p["policy_tree"]:
                validate_tree_changes(
                    self.call("GET", f"git/trees/{p['policy_tree']}?recursive=1"),
                    self.call("GET", f"git/trees/{commit['tree']['sha']}?recursive=1"),
                )
        elif mode == "pinned":
            if commit["tree"]["sha"] != p["approved_tree"]:
                raise GateError("Main differs from the onboarded tree; review the baseline policy")
        else:
            raise GateError("Unknown baseline policy")
        return {"sha": commit["sha"], "tree": commit["tree"]["sha"]}

    def files(self, tree_sha: str) -> dict[str, str]:
        from ..stacks import adapter, get_adapter
        from .staging import MAX_STAGE_FILES, is_excluded, scoped_path

        spec = get_adapter(adapter(profile()))
        workspace_root = profile().get("workspace_root", "")
        tree = self.call("GET", f"git/trees/{tree_sha}?recursive=1")
        limit = MAX_STAGE_FILES if workspace_root else 150
        if tree.get("truncated") or len(tree["tree"]) > limit:
            raise GateError("Repository exceeds pilot tree size limit")
        result = {}
        for entry in tree["tree"]:
            path = entry["path"]
            if is_excluded(path):
                continue
            rel_path = scoped_path(path, workspace_root)
            if rel_path is None:
                continue
            selected = (
                rel_path.startswith(("src/", "tests/", "docs/", "adr/", "specs/"))
                or rel_path.split("/")[-1].startswith("README")
                or spec.is_manifest(rel_path)
            ) or rel_path in {
                "README.md",
                "compose.yaml",
                "Dockerfile",
                "pyproject.toml",
                "uv.lock",
            }
            if profile().get("registry_revision"):
                from ..repositories.models import allowed

                selected = (
                    selected
                    or allowed(path, profile())
                    or rel_path
                    in {
                        "poetry.lock",
                        "requirements.txt",
                        "package.json",
                        "package-lock.json",
                        "pnpm-lock.yaml",
                        "yarn.lock",
                        "tsconfig.json",
                    }
                )
            if not selected:
                continue
            if entry["type"] == "tree":
                continue
            if entry["mode"] != "100644" or entry.get("size", 0) > 512_000:
                raise GateError("Unsupported source mode or oversized file")
            from . import policy

            if not policy.safe_path(path):
                raise GateError("Unsafe source path")
            blob = self.call("GET", "git/blobs/" + entry["sha"])
            result[path] = base64.b64decode(blob["content"], validate=False).decode("utf-8")
        from . import policy

        if sum(len(v.encode()) for v in result.values()) > policy.MAX_REPO_BYTES:
            raise GateError("Repository exceeds workspace size limit")
        return result

    def archive(self, sha: str) -> bytes:
        from .staging import MAX_STAGE_BYTES

        response = self.client.get(f"/repos/{self.repo}/tarball/{sha}")
        if response.is_redirect:
            location = response.headers.get("location", "")
            if not location.startswith("https://codeload.github.com/"):
                raise GateError("GitHub tarball redirect target disallowed")
            with httpx.Client(timeout=60, follow_redirects=False) as codeload:
                response = codeload.get(location)
        if response.is_error or response.is_redirect:
            raise GateError(f"GitHub tarball download failed (HTTP {response.status_code})")
        if len(response.content) > MAX_STAGE_BYTES:
            raise GateError("Repository tarball archive exceeds staging limit")
        return response.content

    def fresh(self, context: dict, *, recovery_candidate=None):
        if context.get("recovery"):
            from ..prs.recovery import validate_head

            validate_head(self, context["recovery"], recovery_candidate)
        if context.get("external_ticket"):
            from ..tickets.broker import fresh_ticket

            fresh_ticket(context["external_ticket"])
        if self.base()["sha"] != context["base"]["sha"]:
            raise GateError("Base changed; create a new run and approve a fresh plan")
        if (
            context.get("issue")
            and self.issue(context["issue"]["number"])["digest"] != context["issue"]["digest"]
        ):
            raise GateError("Ticket changed; create a new run and approve the updated requirement")

    def commit(self, base: dict, files: dict, run_id: str, timestamp: str) -> str:
        tree = self.call(
            "POST",
            "git/trees",
            {
                "base_tree": base["tree"],
                "tree": [
                    {"path": p, "mode": "100644", "type": "blob", "content": c}
                    for p, c in sorted(files.items())
                ],
            },
        )
        # Deterministic timestamp and contents make retry/reconciliation produce the same SHA.
        identity = {"name": "SDLC Studio", "email": "sdlc-studio@users.noreply.github.com", "date": timestamp}
        return self.call(
            "POST",
            "git/commits",
            {
                "message": f"Implement pilot requirement ({run_id})",
                "tree": tree["sha"],
                "parents": [base["sha"]],
                "author": identity,
                "committer": identity,
            },
        )["sha"]

    def publish(self, context: dict, candidate: str, run_id: str, title: str, body: str) -> dict:
        if not re.fullmatch(r"(?:live-[0-9a-f-]{36}|ticket-[0-9a-f]{64})", run_id):
            raise GateError("Invalid run branch identity")
        self.fresh(context)
        branch = "codex/" + run_id
        ref = self.call("GET", "git/ref/heads/" + branch, missing=True)
        if ref and ref["object"]["sha"] != candidate:
            raise GateError("Run branch changed; refusing to overwrite another candidate")
        if not ref:
            self.call("POST", "git/refs", {"ref": "refs/heads/" + branch, "sha": candidate})
        query = urlencode(
            {
                "state": "all",
                "head": self.repo.split("/")[0] + ":" + branch,
                "base": profile()["branch"],
                "per_page": 100,
            }
        )
        prs = self.call("GET", "pulls?" + query)
        if prs:
            pr = prs[0]
            if pr["head"]["sha"] != candidate or pr["state"] != "open":
                raise GateError("Existing run PR changed or closed; human reconciliation required")
        else:
            pr = self.call(
                "POST",
                "pulls",
                {
                    "title": title,
                    "body": body,
                    "head": branch,
                    "base": profile()["branch"],
                    # Regular PR supports private free-tier repos. Body explicitly says CI/human review pending.
                    "maintainer_can_modify": False,
                },
            )
        if pr["head"]["sha"] != candidate:
            raise GateError("PR head changed during publication; human reconciliation required")
        return {"number": pr["number"], "url": pr["html_url"], "candidate": candidate}

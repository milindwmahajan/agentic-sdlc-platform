"""Recovery context and atomic Git lease; no generated code executes in this broker."""

import os
import re
import subprocess
import tempfile
from pathlib import Path

from ..live.policy import GateError, profile


def validate_head(gh, recovery, candidate=None):
    pr = gh.call("GET", f"pulls/{int(recovery['number'])}")
    if (
        pr["state"] != "open"
        or pr.get("merged")
        or pr["head"]["ref"] != recovery["branch"]
        or pr["head"]["repo"]["full_name"].lower() != gh.repo.lower()
        or pr["base"]["ref"] != profile()["branch"]
    ):
        raise GateError("PR closed or its branch identity changed; recovery stopped")
    if pr["head"]["sha"] not in {recovery["head"], candidate}:
        raise GateError("PR head changed externally; refusing to overwrite human commits")
    return pr


def prepare(gh, recovery, base):
    validate_head(gh, recovery)
    if base["sha"] != recovery["base"]:
        raise GateError("Main changed after recovery confirmation; no model call was made")
    old = gh.call("GET", "git/commits/" + recovery["old_base"])
    candidate = gh.call("GET", "git/commits/" + recovery["head"])
    old_files = gh.files(old["tree"]["sha"])
    previous = gh.files(candidate["tree"]["sha"])
    changes = {
        p: {"before": old_files.get(p), "after": previous.get(p)}
        for p in sorted(old_files.keys() | previous.keys())
        if old_files.get(p) != previous.get(p)
    }
    return {
        **recovery,
        "previous_verified_diff": changes,
        "instructions": "Integrate the previous verified diff into current main. Preserve current main behavior and approved acceptance criteria. Never restore the old tree wholesale. Old tests and reviews are historical only; all evidence must be regenerated.",
    }


def lease_push(repo, branch, expected, candidate):
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo):
        raise GateError("Invalid repository identity")
    if not re.fullmatch(r"codex/(?:live-[0-9a-f-]{36}|ticket-[0-9a-f]{64})", branch):
        raise GateError("Recovery is restricted to platform-owned branches")
    if not all(re.fullmatch(r"[0-9a-f]{40}", sha) for sha in (expected, candidate)):
        raise GateError("Invalid commit identity")
    with tempfile.TemporaryDirectory(prefix="sdlc-lease-") as directory:
        askpass = Path(directory) / "askpass"
        askpass.write_text(
            '#!/bin/sh\ncase "$1" in *Username*) printf "%s" x-access-token;; *) printf "%s" "$LIVE_GITHUB_TOKEN";; esac\n'
        )
        askpass.chmod(0o700)
        # Minimal environment prevents inherited Git tracing/config/hooks from exposing credentials.
        env = {
            "PATH": os.environ["PATH"],
            "HOME": directory,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_ASKPASS": str(askpass),
            "LIVE_GITHUB_TOKEN": os.environ.get("LIVE_GITHUB_TOKEN", ""),
        }
        commands = [
            ["init", "--bare", "."],
            ["remote", "add", "origin", f"https://github.com/{repo}.git"],
            ["fetch", "--no-tags", "origin", candidate],
            [
                "push",
                "--porcelain",
                f"--force-with-lease=refs/heads/{branch}:{expected}",
                "origin",
                f"{candidate}:refs/heads/{branch}",
            ],
        ]
        for command in commands:
            try:
                result = subprocess.run(
                    ["git", *command], cwd=directory, env=env, capture_output=True, timeout=120, check=False
                )
            except (OSError, subprocess.TimeoutExpired):
                raise GateError(
                    "Git lease operation unconfirmed; refresh PR status before retrying"
                ) from None
            if result.returncode:
                raise GateError(
                    "Git lease update refused or unavailable; no unchecked force push was attempted"
                )


def publish(gh, context, candidate):
    recovery = context["recovery"]
    gh.fresh(context, recovery_candidate=candidate)
    pr = validate_head(gh, recovery, candidate)
    if pr["head"]["sha"] != candidate:
        lease_push(gh.repo, recovery["branch"], recovery["head"], candidate)
    pr = validate_head(gh, recovery, candidate)
    if pr["head"]["sha"] != candidate:
        raise GateError("PR update unconfirmed; refresh GitHub before further action")
    return {"number": pr["number"], "url": pr["html_url"], "candidate": candidate}

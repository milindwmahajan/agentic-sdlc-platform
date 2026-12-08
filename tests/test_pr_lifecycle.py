from copy import deepcopy
from types import SimpleNamespace

import pytest
from sdlc_platform.live.policy import GateError
from sdlc_platform.live.task_contracts import approval_digest
from sdlc_platform.prs import recovery, service

OLD, HEAD, BASE, NEW = (x * 40 for x in "abcd")
BRANCH = "codex/live-00000000-0000-0000-0000-000000000001"
PR = {
    "number": 2,
    "state": "open",
    "merged": False,
    "mergeable": True,
    "head": {"sha": HEAD, "ref": BRANCH, "repo": {"full_name": "o/r"}},
    "base": {"ref": "main"},
    "html_url": "https://github.com/o/r/pull/2",
}
REC = {"number": 2, "head": HEAD, "base": BASE, "old_base": OLD, "branch": BRANCH}


@pytest.mark.parametrize(
    "patch,base,want",
    [
        ({}, OLD, "pr_open_clean"),
        ({}, BASE, "pr_behind_base"),
        ({"mergeable": False}, BASE, "pr_conflicted"),
        ({"mergeable_state": "dirty"}, OLD, "pr_conflicted"),
        ({"state": "closed"}, BASE, "pr_closed_unmerged"),
        ({"state": "closed", "merged": True, "merged_at": "now", "merge_commit_sha": NEW}, BASE, "pr_merged"),
        ({"mergeable": None}, OLD, "pr_status_pending"),
    ],
)
def test_classification(patch, base, want):
    result = service.classify({**PR, **patch}, base, OLD, HEAD)
    assert result["state"] == want
    assert not result["external_head"]
    assert result["merge_commit_sha"] == (NEW if want == "pr_merged" else None)


def test_external_head_is_never_treated_as_our_evidence():
    assert service.classify(PR, BASE, OLD, NEW)["external_head"]


class GitHub:
    repo = "o/r"

    def __init__(self, pr=None):
        self.pr = deepcopy(pr or PR)
        self.calls = []

    def call(self, method, path):
        self.calls.append(path)
        if path.startswith("pulls/"):
            return deepcopy(self.pr)
        return {"tree": {"sha": path.split("/")[-1]}}

    def files(self, tree):
        return {"src/app.py": "old" if tree == OLD else "feature", "README.md": "unchanged"}

    def fresh(self, context, **kwargs):
        pass


@pytest.fixture(autouse=True)
def configured(monkeypatch):
    monkeypatch.setattr(recovery, "profile", lambda: {"branch": "main"})


@pytest.mark.parametrize("change", ["external", "closed", "target", "fork", "branch"])
def test_head_identity_fail_closed(change):
    gh = GitHub()
    if change == "external":
        gh.pr["head"]["sha"] = NEW
    elif change == "closed":
        gh.pr["state"] = "closed"
    elif change == "target":
        gh.pr["base"]["ref"] = "release"
    elif change == "fork":
        gh.pr["head"]["repo"]["full_name"] = "attacker/r"
    else:
        gh.pr["head"]["ref"] = "human"
    with pytest.raises(GateError):
        recovery.validate_head(gh, REC)


def test_recovery_context_contains_only_previous_changes_and_approved_plan():
    result = recovery.prepare(GitHub(), {**REC, "approved_plan": ["preserve behavior"]}, {"sha": BASE})
    assert result["previous_verified_diff"] == {"src/app.py": {"before": "old", "after": "feature"}}
    assert result["approved_plan"] == ["preserve behavior"]
    assert "evidence" not in result


def test_changed_main_stops_before_reading_candidate():
    gh = GitHub()
    with pytest.raises(GateError, match="Main changed"):
        recovery.prepare(gh, REC, {"sha": NEW})
    assert gh.calls == ["pulls/2"]


def test_approval_binds_new_base_and_recovery_head():
    original = {"base": OLD}
    new = {"base": BASE, "recovery": REC}
    assert approval_digest(original) != approval_digest(new)
    assert approval_digest(new) != approval_digest({**new, "recovery": {**REC, "head": NEW}})


def test_publish_uses_lease_and_reconciles_success(monkeypatch):
    gh = GitHub()
    calls = []

    def push(*args):
        calls.append(args)
        gh.pr["head"]["sha"] = NEW

    monkeypatch.setattr(recovery, "lease_push", push)
    assert recovery.publish(gh, {"recovery": REC}, NEW)["candidate"] == NEW
    assert calls == [("o/r", BRANCH, HEAD, NEW)]
    recovery.publish(gh, {"recovery": REC}, NEW)
    assert len(calls) == 1


def test_external_head_never_calls_push(monkeypatch):
    gh = GitHub()
    gh.pr["head"]["sha"] = OLD
    monkeypatch.setattr(recovery, "lease_push", lambda *a: pytest.fail("Unsafe write"))
    with pytest.raises(GateError, match="externally"):
        recovery.publish(gh, {"recovery": REC}, NEW)


def test_git_push_has_exact_lease_and_never_logs_secret(monkeypatch):
    calls = []
    monkeypatch.setenv("LIVE_GITHUB_TOKEN", "secret-fixture")

    def run(args, **kwargs):
        calls.append(args)
        assert "secret-fixture" not in repr(args)
        assert kwargs["env"]["GIT_TERMINAL_PROMPT"] == "0"
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(recovery.subprocess, "run", run)
    recovery.lease_push("o/r", BRANCH, HEAD, NEW)
    assert calls[-1] == [
        "git",
        "push",
        "--porcelain",
        f"--force-with-lease=refs/heads/{BRANCH}:{HEAD}",
        "origin",
        f"{NEW}:refs/heads/{BRANCH}",
    ]


def test_lease_failure_is_closed(monkeypatch):
    monkeypatch.setattr(recovery.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=1))
    with pytest.raises(GateError, match="refused"):
        recovery.lease_push("o/r", BRANCH, HEAD, NEW)


@pytest.mark.parametrize("race", [False, True])
def test_real_git_lease_rejects_racing_human_commit(tmp_path, monkeypatch, race):
    """Exercise Git's server-side compare-and-swap against a local bare remote."""
    import os
    import subprocess

    remote = tmp_path / "remote.git"
    actual = subprocess.run
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "Fixture",
        "GIT_AUTHOR_EMAIL": "fixture@example.invalid",
        "GIT_COMMITTER_NAME": "Fixture",
        "GIT_COMMITTER_EMAIL": "fixture@example.invalid",
    }

    def git(*args, input=None):
        return actual(
            ["git", "--git-dir", str(remote), *args],
            input=input,
            env=env,
            text=True,
            capture_output=True,
            check=True,
        ).stdout.strip()

    actual(["git", "init", "--bare", str(remote)], capture_output=True, check=True)
    tree = git("mktree", input="")
    old = git("commit-tree", tree, "-m", "old")
    new = git("commit-tree", tree, "-p", old, "-m", "verified")
    human = git("commit-tree", tree, "-p", old, "-m", "human")
    git("update-ref", "refs/heads/" + BRANCH, old)
    git("update-ref", "refs/heads/candidate", new)

    def run(args, **kwargs):
        if args[1:4] == ["remote", "add", "origin"]:
            args = [*args[:-1], str(remote)]
        if args[1] == "push" and race:
            git("update-ref", "refs/heads/" + BRANCH, human)
        return actual(args, **kwargs)

    monkeypatch.setattr(recovery.subprocess, "run", run)
    if race:
        with pytest.raises(GateError, match="refused"):
            recovery.lease_push("o/r", BRANCH, old, new)
    else:
        recovery.lease_push("o/r", BRANCH, old, new)
    assert git("rev-parse", "refs/heads/" + BRANCH) == (human if race else new)


def test_recovery_baseline_failure_spends_no_model_calls(monkeypatch):
    from sdlc_platform.live import activities

    class BaselineGitHub(GitHub):
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def base(self):
            return {"sha": BASE, "tree": BASE}

    monkeypatch.setattr(activities, "GitHub", BaselineGitHub)
    monkeypatch.setattr(activities, "validate_run_configuration", lambda c: None)
    monkeypatch.setattr(activities, "validate_model_access", lambda c: None)
    monkeypatch.setattr(activities, "profile", lambda: {"manifest_hashes": {}})
    monkeypatch.setattr(activities, "verify", lambda files, baseline, sha: [{"status": "failed"}])
    monkeypatch.setattr(activities, "Model", lambda: pytest.fail("Paid call before passing baseline"))
    with pytest.raises(GateError, match="Baseline verification failed"):
        activities.live_prepare.__wrapped__(
            {
                "_recovery": REC,
                "_model_config": {"roles": {}},
                "requirement": "Preserve behavior",
                "criteria": ["Works"],
            }
        )

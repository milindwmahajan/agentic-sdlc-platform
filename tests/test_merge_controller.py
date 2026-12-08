from copy import deepcopy
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sdlc_platform import api
from sdlc_platform.live import merge
from sdlc_platform.live.policy import GateError
from sdlc_platform.live.task_contracts import approval_digest

SHA = "a" * 40
BASE = "b" * 40


@pytest.fixture
def setup(monkeypatch):
    policy = {"mode": "automatic", "revision": 2}
    profile = {"branch": "main", "id": "policy"}
    context = {
        "image": "image",
        "base": {"sha": BASE},
        "merge_policy": policy,
        "profile": profile,
        "model_config": {},
    }
    evidence = [
        {"kind": kind, "candidate": SHA, "status": "passed", "tests": 5, "findings": []}
        for kind in ["unit_tests", "regression_tests", "lint", "code_review", "security_review"]
    ]
    request = {
        "context": context,
        "candidate": SHA,
        "pr": {"number": 2},
        "evidence": evidence,
        "approved_plan": approval_digest(context),
        "plan_digest": approval_digest(context),
    }
    pr = {
        "state": "open",
        "draft": False,
        "merged": False,
        "head": {"sha": SHA, "repo": {"full_name": "owner/repo"}},
        "base": {"ref": "main", "repo": {"full_name": "owner/repo"}},
        "mergeable": True,
        "mergeable_state": "clean",
    }
    protection = {
        "required_status_checks": {
            "strict": True,
            "checks": [{"context": merge.REQUIRED_CHECK, "app_id": 123}],
        },
        "enforce_admins": {"enabled": True},
    }
    checks = {
        "total_count": 1,
        "check_runs": [
            {
                "name": merge.REQUIRED_CHECK,
                "head_sha": SHA,
                "status": "completed",
                "conclusion": "success",
                "app": {"id": 123, "slug": "github-actions"},
            }
        ],
    }
    state = {
        "policy": policy,
        "pr": pr,
        "protection": protection,
        "checks": checks,
        "statuses": {"total_count": 0, "statuses": []},
        "writes": [],
        "stale": False,
        "write_error": False,
        "merged_after_error": False,
    }

    class Repo:
        repo = "owner/repo"

        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

        def fresh(self, c):
            if state["stale"]:
                raise GateError("Base changed")

        def call(self, method, path, body=None):
            if method == "PUT":
                state["writes"].append(body)
                if state["write_error"]:
                    state["pr"]["merged"] = state["merged_after_error"]
                    state["pr"]["merge_commit_sha"] = "merged-sha"
                    raise TimeoutError("untrusted secret response")
                return {"merged": True, "sha": "merged-sha"}
            if path.startswith("pulls/"):
                return state["pr"]
            if path.startswith("branches/"):
                return state["protection"]
            if "/check-runs" in path:
                return state["checks"]
            if "/status" in path:
                return state["statuses"]
            if path.startswith("git/commits/"):
                return {"parents": [{"sha": BASE}, {"sha": SHA}]}
            raise AssertionError(path)

    monkeypatch.setattr(merge, "GitHub", Repo)
    monkeypatch.setattr(merge, "profile", lambda: profile)
    monkeypatch.setattr(merge, "get_merge_policy", lambda: state["policy"])
    monkeypatch.setattr(merge, "image_id", lambda: "image")
    monkeypatch.setattr(merge, "validate_run_configuration", lambda _: None)
    return request, state


def test_eligible_merge_uses_expected_head_and_no_bypass(setup):
    request, state = setup
    assert merge.check_merge(request)["status"] == "eligible"
    assert not state["writes"]
    assert merge.execute_merge(request)["status"] == "merged"
    assert state["writes"] == [
        {"sha": SHA, "merge_method": "merge", "commit_title": "Merge verified SDLC change"}
    ]


@pytest.mark.parametrize(
    "change",
    [
        "revoked",
        "head",
        "base",
        "draft",
        "conflict",
        "evidence",
        "plan",
        "profile",
        "strict",
        "admins",
        "app_binding",
        "stale_human_review",
        "failed_check",
        "wrong_sha",
        "pagination",
        "failed_status",
    ],
)
def test_blockers_never_merge(setup, change):
    request, state = setup
    if change == "revoked":
        state["policy"] = {"mode": "manual", "revision": 3}
    if change == "head":
        state["pr"]["head"]["sha"] = "changed"
    if change == "base":
        state["stale"] = True
    if change == "draft":
        state["pr"]["draft"] = True
    if change == "conflict":
        state["pr"]["mergeable"] = False
    if change == "evidence":
        request["evidence"][3]["findings"] = ["Blocking defect"]
    if change == "plan":
        request["approved_plan"] = "wrong"
    if change == "profile":
        request["context"]["profile"] = {}
    if change == "strict":
        state["protection"]["required_status_checks"]["strict"] = False
    if change == "admins":
        state["protection"]["enforce_admins"]["enabled"] = False
    if change == "app_binding":
        state["protection"]["required_status_checks"]["checks"][0]["app_id"] = -1
    if change == "stale_human_review":
        state["protection"]["required_pull_request_reviews"] = {
            "required_approving_review_count": 1,
            "dismiss_stale_reviews": False,
        }
    if change == "failed_check":
        state["checks"]["check_runs"][0]["conclusion"] = "failure"
    if change == "wrong_sha":
        state["checks"]["check_runs"][0]["head_sha"] = "other"
    if change == "pagination":
        state["checks"]["total_count"] = 101
    if change == "failed_status":
        state["statuses"] = {"total_count": 1, "statuses": [{"state": "failure"}]}
    with pytest.raises(GateError):
        merge.execute_merge(request)
    assert not state["writes"]


@pytest.mark.parametrize("change", ["queued", "missing", "untrusted", "human_review", "unknown_mergeability"])
def test_pending_requirements_wait_without_writing(setup, change):
    request, state = setup
    if change == "queued":
        state["checks"]["check_runs"][0]["status"] = "queued"
    if change == "missing":
        state["checks"] = {"total_count": 0, "check_runs": []}
    if change == "untrusted":
        state["checks"]["check_runs"][0]["app"]["id"] = 999
    if change == "human_review":
        state["pr"]["mergeable_state"] = "blocked"
    if change == "unknown_mergeability":
        state["pr"]["mergeable"] = None
    assert merge.execute_merge(request)["status"] == "waiting"
    assert not state["writes"]


def test_completed_merge_reconciles_without_second_write_even_after_policy_revocation(setup):
    request, state = setup
    state["pr"].update(merged=True, merge_commit_sha="merged-sha")
    state["policy"] = {"mode": "manual", "revision": 3}
    assert merge.execute_merge(request)["reconciled"]
    assert not state["writes"]


@pytest.mark.parametrize("completed", [True, False])
def test_ambiguous_write_is_read_back_never_blindly_repeated(setup, completed):
    request, state = setup
    state.update(write_error=True, merged_after_error=completed)
    if completed:
        assert merge.execute_merge(request)["status"] == "merged"
    else:
        with pytest.raises(GateError, match="unconfirmed") as exc:
            merge.execute_merge(request)
        assert "secret" not in str(exc.value)
    assert len(state["writes"]) == 1


def test_policy_and_override_are_bound_to_plan(setup):
    request, _ = setup
    changed = deepcopy(request["context"])
    changed["merge_policy"]["mode"] = "manual"
    assert approval_digest(changed) != request["approved_plan"]


def test_policy_api_rejects_failed_prerequisites_and_supports_manual_revocation(monkeypatch):
    async def status():
        return {"ready": True}

    async def execute(*args, **kwargs):
        return {"ready": False, "reason": "Missing strict branch protection"}

    monkeypatch.setattr(api, "live_status", status)
    api.app.state.temporal = SimpleNamespace(execute_workflow=execute)
    writes = []
    monkeypatch.setattr(
        api, "save_merge_policy", lambda mode, rev: writes.append(mode) or {"mode": mode, "revision": rev + 1}
    )
    client = TestClient(api.app)
    headers = {"Origin": "http://127.0.0.1:4180", "X-SDLC-Client": "local-demo"}
    assert (
        client.post(
            "/v1/merge-policy", json={"mode": "automatic", "expected_revision": 0}, headers=headers
        ).status_code
        == 422
    )
    assert writes == []
    assert (
        client.post(
            "/v1/merge-policy", json={"mode": "manual", "expected_revision": 0}, headers=headers
        ).status_code
        == 200
    )
    assert writes == ["manual"]
    assert client.post("/v1/merge-policy", json={"mode": "manual", "expected_revision": 0}).status_code == 403

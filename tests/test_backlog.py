from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from sdlc_platform import api
from sdlc_platform.backlog import routes, worker
from sdlc_platform.backlog.models import AIResult, Draft, check
from sdlc_platform.tickets.providers import GitHubTickets


@pytest.fixture
def github(monkeypatch):
    response = Mock(status_code=201)
    response.json.return_value = {"number": 7, "html_url": "https://github.com/o/r/issues/7", "labels": []}
    gh = Mock(repo="o/r")
    gh.call.return_value = []
    gh.client.post.return_value = response
    gh.__enter__ = Mock(return_value=gh)
    gh.__exit__ = Mock(return_value=False)
    monkeypatch.setattr("sdlc_platform.live.providers.GitHub", lambda: gh)
    return gh, response


def publish(**kw):
    return GitHubTickets().publish_approved(
        {"title": "Filter tasks", "body": "Requirement"}, "<!-- marker -->", [], **kw
    )


def test_publish_one_write_and_reconcile_without_second_write(github):
    gh, _ = github
    assert publish()["status"] == "completed" and gh.client.post.call_count == 1
    gh.call.return_value = [
        {"number": 7, "html_url": "https://github.com/o/r/issues/7", "body": "Requirement <!-- marker -->"}
    ]
    assert publish()["number"] == 7 and gh.client.post.call_count == 1


def test_publish_forbidden_is_actionable(github):
    gh, r = github
    r.status_code = 403
    result = publish()
    assert result["status"] == "forbidden" and "Issues: write" in result["message"]
    assert gh.client.post.call_count == 1


def test_ambiguous_write_never_retried(github):
    gh, _ = github
    gh.client.post.side_effect = TimeoutError()
    assert publish()["status"] == "uncertain"
    assert publish(reconcile_only=True)["status"] == "uncertain"
    assert gh.client.post.call_count == 1


def test_readiness_requires_questions_resolved():
    d = Draft(
        title="Filter tasks",
        requirement="Filter task list by status",
        acceptance_criteria=["Only matching tasks returned"],
        questions=["Which statuses?"],
    ).model_dump()
    i = {"id": "one", "revision": 1, "repository": "o/r", "updated_at": "2026-12-03T00:00:00Z", "draft": d}
    assert check(i)["status"] == "Needs Clarification"


@pytest.mark.parametrize("count", [0, 6])
def test_ai_draft_bounds(count):
    with pytest.raises(ValueError):
        AIResult.model_validate({"drafts": [Draft().model_dump()] * count})


def test_manual_api_does_not_call_model_and_protects_origin(monkeypatch):
    monkeypatch.setattr(routes.store, "create", lambda d, r: {"id": "one", "state": "draft"})
    monkeypatch.setattr(
        worker.Model, "complete", lambda *a: pytest.fail("Manual authoring must not call model")
    )
    c = TestClient(api.app)
    assert c.post("/v1/backlog", json={"title": "Idea"}).status_code == 403
    assert (
        c.post(
            "/v1/backlog",
            json={"title": "Idea"},
            headers={"origin": "http://127.0.0.1:4180", "x-sdlc-client": "local-demo"},
        ).status_code
        == 201
    )


def test_ai_uses_planner_and_repo_context_before_generation(monkeypatch):
    calls = []
    gh = Mock()
    gh.__enter__ = Mock(return_value=gh)
    gh.__exit__ = Mock(return_value=False)
    gh.base.side_effect = lambda: calls.append("base") or {"sha": "abc", "tree": "tree"}
    gh.files.side_effect = lambda _: (
        calls.append("files")
        or {"README.md": "Task application", "src/task_tracker/main.py": '@app.get("/tasks")'}
    )
    monkeypatch.setattr(worker, "GitHub", lambda: gh)
    monkeypatch.setattr(worker, "profile", lambda: {"repository": "o/r"})
    monkeypatch.setattr(worker, "github_issues", lambda: calls.append("issues") or [])
    monkeypatch.setattr(worker, "get_model_profile", lambda: {"selection": None})
    monkeypatch.setattr(worker, "runner_health", lambda: {"ready": True, "model_catalog": {"defaults": {}}})
    monkeypatch.setattr(worker, "configuration", dict)
    monkeypatch.setattr(worker, "resolve_selection", lambda *a: {})
    monkeypatch.setattr(worker.store, "listing", lambda: {"items": []})

    def complete(_, role, instructions, context):
        assert calls == ["base", "files", "issues"] and role == "planner"
        assert "README.md" in context["repository_context"]
        return {"drafts": [Draft(title="Incomplete generated draft").model_dump()]}, {"tokens": 1}

    monkeypatch.setattr(worker.Model, "complete", complete)
    drafts, result = worker.draft_with_ai(
        {"payload": {"repository": "o/r", "idea": "Filter tasks", "answers": [], "session_id": "one"}}
    )
    assert drafts[0]["questions"] and result["base_sha"] == "abc"

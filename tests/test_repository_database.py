import os
from concurrent.futures import ThreadPoolExecutor

import pytest
from sdlc_platform.backlog import store as backlog
from sdlc_platform.backlog.models import Draft
from sdlc_platform.live.policy import GateError
from sdlc_platform.repositories import store
from sdlc_platform.repositories.context import for_slug, require_ready, scope
from sdlc_platform.repositories.models import PILOT, RepositoryInput
from sdlc_platform.storage import connection, migrate, reserve_live_run
from sdlc_platform.tickets import store as tickets
from sdlc_platform.tickets.models import ticket


@pytest.fixture(autouse=True)
def db(monkeypatch):
    url = os.environ.get("TICKET_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Disposable PostgreSQL required")
    monkeypatch.setenv("DATABASE_URL", url)
    migrate()
    with connection() as c:
        c.execute(
            "TRUNCATE repositories,repository_run_slots,repository_intake_config,live_run_slot,backlog_items,backlog_versions,backlog_jobs,backlog_sessions,backlog_requests,ticket_config,ticket_intakes,external_tickets,webhook_inbox"
        )
    migrate()
    yield
    with connection() as c:
        c.execute("TRUNCATE repository_run_slots,repository_intake_config,live_run_slot")


def add(slug="team/one"):
    return store.save(RepositoryInput(slug=slug, display_name=slug).model_dump())


def ready(slug="team/one"):
    i = add(slug)
    return store.doctor_result(
        slug, i["revision"], {"ready": True}, {"id": "python-pytest-ruff", "baseline_tests": 1}
    )


def test_webhook_route_does_not_inherit_seed_preflight(monkeypatch):
    monkeypatch.setenv("TICKET_REPOSITORY", "team/other")
    with connection() as c:
        c.execute(
            "INSERT INTO repositories SELECT 'team/other',revision,payload FROM repositories WHERE slug=%s",
            (PILOT,),
        )
    migrate()
    destination = store.get("team/other")
    assert destination["slug"] == "team/other" and destination["status"] == "draft"
    assert "execution" not in destination
    assert store.get(PILOT)["status"] == "ready"
    migrate()
    assert store.get("team/other") == destination


def test_seed_is_backward_compatible_and_migration_does_not_overwrite():
    assert store.get(PILOT)["status"] == "ready"
    original = store.get(PILOT)["execution"]
    store.disable(PILOT, 1)
    migrate()
    assert store.get(PILOT)["status"] == "disabled"
    assert store.get(PILOT)["execution"] == original


def test_create_edit_cas_and_readiness_invalidation():
    i = ready()
    old = store.execution(i["slug"], ready=True)
    data = {k: i[k] for k in RepositoryInput.model_fields}
    edited = store.save({**data, "display_name": "Updated"}, i["revision"])
    assert edited["status"] == "draft" and edited["revision"] == 3 and not edited["doctor"]
    with pytest.raises(GateError):
        store.save(data, i["revision"])
    with scope(old), pytest.raises(GateError):
        require_ready()
    with pytest.raises(GateError):
        store.execution(i["slug"], ready=True)


def test_doctor_stale_results_cannot_enable_edited_profile():
    i = add()
    store.disable(i["slug"], 1)
    with pytest.raises(GateError):
        store.doctor_result(i["slug"], 1, {"ready": True}, {})
    assert store.get(i["slug"])["status"] == "disabled"


def test_concurrent_edits_only_one_wins():
    i = add()
    data = {k: i[k] for k in RepositoryInput.model_fields}

    def edit(n):
        try:
            return store.save({**data, "display_name": str(n)}, 1)["revision"]
        except GateError:
            return None

    with ThreadPoolExecutor(max_workers=8) as pool:
        result = list(pool.map(edit, range(12)))
    assert result.count(2) == 1


def test_per_repository_slots_allow_independent_runs_and_reject_same_repo_races():
    ready()
    ready("team/two")
    with for_slug("team/one"):
        assert reserve_live_run("one", "digest")
        assert not reserve_live_run("other", "other")
    with for_slug("team/two"):
        assert reserve_live_run("two", "digest")
    with for_slug(PILOT):
        assert reserve_live_run("pilot", "p")
    assert not reserve_live_run("legacy-pilot", "different")


def test_backlog_and_intake_are_repository_scoped_and_profiles_frozen():
    ready()
    ready("team/two")
    d = Draft(
        title="Filter results",
        requirement="Allow users to filter results.",
        acceptance_criteria=["Return matching results only."],
    ).model_dump()
    ids = []
    for slug in ["team/one", "team/two"]:
        with for_slug(slug):
            i = backlog.create(d, slug)
            ids.append(i["id"])
            assert len(backlog.listing()["items"]) == 1
            tickets.save_config(
                {"mode": "auto_plan_on_ready_label", "trigger_label": "approved", "poll_interval": 60}, 0
            )
            t = ticket(
                "github",
                1,
                "#1",
                "Filter results",
                "## Requirement\nFilter the results.\n## Acceptance Criteria\n- Return matching results only.",
                ["approved"],
                f"https://github.com/{slug}/issues/1",
                "2026-12-03T10:00:00Z",
                slug,
            )
            assert tickets.observe(t, "poll")["outcome"] == "queued"
            assert len(tickets.list_intakes()) == 1
    with for_slug("team/one"):
        with pytest.raises(backlog.Conflict):
            backlog.get(ids[1])
        assert tickets.config()["trigger_label"] == "approved"
    with for_slug(PILOT):
        assert tickets.config()["mode"] == "manual_only"
    with connection() as c:
        rows = c.execute(
            "SELECT repository,repository_profile FROM ticket_intakes ORDER BY repository"
        ).fetchall()
    assert [r[1]["repository"] for r in rows] == ["team/one", "team/two"]


def test_api_registry_crud_and_default_repository_disable_gate(monkeypatch):
    monkeypatch.setenv("SDLC_MODE", "hybrid")
    from fastapi.testclient import TestClient
    from sdlc_platform import api

    monkeypatch.setenv("SDLC_REPOSITORY_REGISTRY", "1")
    c = TestClient(api.app)
    headers = {"origin": "http://127.0.0.1:4180", "x-sdlc-client": "local-demo"}
    value = c.post(
        "/v1/repositories",
        headers=headers,
        json=RepositoryInput(slug="team/api", display_name="API").model_dump(),
    )
    assert value.status_code == 201
    assert c.get("/v1/repositories").status_code == 200
    disabled = c.post(
        "/v1/repositories/disable", headers=headers, json={"slug": PILOT, "expected_revision": 1}
    )
    assert disabled.status_code == 200
    headers["idempotency-key"] = "00000000-0000-0000-0000-000000000001"
    response = c.post(
        "/v1/live/runs",
        headers=headers,
        json={
            "title": "A test task",
            "requirement": "Preserve existing behavior.",
            "criteria": ["No regressions"],
        },
    )
    assert response.status_code == 409 and "preflight" in response.text.lower()


def test_one_repository_poll_failure_does_not_starve_other_repositories(monkeypatch):
    import asyncio

    from sdlc_platform.repositories.context import selected
    from sdlc_platform.tickets import engine

    for slug in ("team/one", "team/two"):
        ready(slug)
        with for_slug(slug):
            tickets.save_config(
                {"mode": "auto_plan_on_ready_label", "trigger_label": "ready-for-ai", "poll_interval": 60}, 0
            )
    visited = []

    def browse():
        visited.append(selected())
        if selected() == "team/one":
            raise GateError("Token access revoked")
        return []

    async def dispatch(client):
        visited.append("dispatch")

    async def stop(seconds):
        raise asyncio.CancelledError

    monkeypatch.setattr(engine, "github_issues", browse)
    monkeypatch.setattr(engine, "dispatch_one", dispatch)
    monkeypatch.setattr(engine.asyncio, "sleep", stop)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(engine.intake_loop(None))
    assert visited == ["team/one", "team/two", "dispatch"]

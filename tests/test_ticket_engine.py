import asyncio
from unittest.mock import AsyncMock

import pytest
from sdlc_platform.tickets import engine
from sdlc_platform.tickets.models import ticket
from temporalio.service import RPCError, RPCStatusCode


@pytest.fixture
def dispatch(monkeypatch):
    t = ticket(
        "github",
        7,
        "#7",
        "Filter tasks",
        "## Requirement\nFilter tasks by status.\n## Acceptance Criteria\n- Return matching tasks.",
        ["ready-for-ai"],
        "https://github.com/o/r/issues/7",
        "2026-12-03T10:00:00Z",
        "o/r",
    )
    row = {
        "id": "ticket-test",
        "ticket": t.model_dump(),
        "source": "poll",
        "config_revision": 1,
        "dispatch": None,
    }
    outcomes = []
    monkeypatch.setattr(engine.store, "claim", lambda: row)
    monkeypatch.setattr(
        engine.store,
        "config",
        lambda: {"mode": "auto_plan_on_ready_label", "revision": 1, "trigger_label": "ready-for-ai"},
    )
    monkeypatch.setattr(engine.store, "finish", lambda *args: outcomes.append(args))
    monkeypatch.setattr(engine.store, "freeze_dispatch", lambda _, value: value)
    monkeypatch.setattr(engine, "fresh_ticket", lambda _: t)
    monkeypatch.setattr(
        engine,
        "runner_health",
        lambda: {"ready": True, "model_catalog": {"defaults": {}}, "model_config": {}},
    )
    monkeypatch.setattr(engine, "get_model_profile", lambda: {"selection": None})
    monkeypatch.setattr(engine, "resolve_selection", lambda *args: {"roles": {}})
    monkeypatch.setattr(engine, "reserve_live_run", lambda *args: True)
    client = type("Client", (), {})()
    handle = type(
        "Handle", (), {"describe": AsyncMock(side_effect=RPCError("missing", RPCStatusCode.NOT_FOUND, b""))}
    )()
    client.get_workflow_handle = lambda _: handle
    client.start_workflow = AsyncMock()
    return client, handle, row, t, outcomes


def test_dispatch_always_manual_and_no_approval(dispatch):
    client, _, _, _, outcomes = dispatch
    asyncio.run(engine.dispatch_one(client))
    args = client.start_workflow.call_args.args[1]
    assert args["_merge_policy"]["mode"] == "manual" and "approved_plan" not in args
    assert outcomes[-1][1] == "started"


@pytest.mark.parametrize("cause", ["revoked", "label_removed", "closed", "slot_busy", "runner_unavailable"])
def test_dispatch_blockers_never_start(cause, dispatch, monkeypatch):
    client, _, _, t, outcomes = dispatch
    if cause == "revoked":
        monkeypatch.setattr(engine.store, "config", lambda: {"mode": "manual_only", "revision": 2})
    if cause == "label_removed":
        monkeypatch.setattr(engine, "fresh_ticket", lambda _: t.model_copy(update={"labels": []}))
    if cause == "closed":
        monkeypatch.setattr(engine, "fresh_ticket", lambda _: t.model_copy(update={"open": False}))
    if cause == "slot_busy":
        monkeypatch.setattr(engine, "reserve_live_run", lambda *a: False)
    if cause == "runner_unavailable":
        monkeypatch.setattr(engine, "runner_health", lambda: {"ready": False})
    asyncio.run(engine.dispatch_one(client))
    client.start_workflow.assert_not_called()
    assert outcomes[-1][1] in {"blocked", "queued"}


def test_existing_temporal_run_reconciles_even_if_policy_revoked(dispatch, monkeypatch):
    client, handle, _, _, outcomes = dispatch
    handle.describe.side_effect = None
    monkeypatch.setattr(engine.store, "config", lambda: pytest.fail("Reconcile before changed policy"))
    asyncio.run(engine.dispatch_one(client))
    client.start_workflow.assert_not_called()
    assert outcomes[-1][1] == "started"


def test_ambiguous_start_retains_same_intent(dispatch):
    client, _, _, _, outcomes = dispatch
    client.start_workflow.side_effect = TimeoutError()
    asyncio.run(engine.dispatch_one(client))
    assert outcomes[-1][0] == "ticket-test" and outcomes[-1][1] == "queued"
    assert client.start_workflow.call_count == 1


@pytest.mark.parametrize("no_providers", [False, True])
def test_unavailable_project_model_blocks_intake(dispatch, monkeypatch, no_providers):
    from sdlc_platform.live.catalog import resolve_selection

    client, _, _, _, outcomes = dispatch
    monkeypatch.setattr(engine, "resolve_selection", resolve_selection)
    monkeypatch.setattr(engine, "get_model_profile", lambda: {"selection": {"planner": "removed"}})
    monkeypatch.setattr(
        engine,
        "runner_health",
        lambda: {
            "ready": not no_providers,
            "model_unavailable": no_providers,
            "reason": "Configure a provider key",
            "model_catalog": {"roles": ["planner"], "options": []},
            "model_config": {},
        },
    )
    asyncio.run(engine.dispatch_one(client))
    assert outcomes[-1][1] == "blocked"
    assert ("provider key" if no_providers else "project models") in outcomes[-1][2]
    client.start_workflow.assert_not_called()

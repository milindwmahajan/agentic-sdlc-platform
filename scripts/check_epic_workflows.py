"""Backlog approval → durable intake → real Temporal plan gate, with fake model activities."""

import asyncio
import os
from unittest.mock import patch

import check_live_workflows as fixture
import check_ticket_workflows as intake_fixture
from sdlc_platform.backlog import store
from sdlc_platform.backlog.models import Draft
from sdlc_platform.epics import store as epics
from sdlc_platform.storage import connection, migrate
from sdlc_platform.tickets import engine
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Worker


async def main():
    os.environ["DATABASE_URL"] = os.environ["TICKET_TEST_DATABASE_URL"]
    migrate()
    with connection() as c:
        c.execute(
            "TRUNCATE backlog_items,backlog_versions,backlog_jobs,backlog_sessions,backlog_requests,ticket_config,ticket_intakes,external_tickets,webhook_inbox,live_run_slot,run_snapshots"
        )
    goal = {
        "title": "Task delivery",
        "outcome": "Provide a read-only task retrieval endpoint",
        "success_criteria": ["Users retrieve stored tasks"],
    }
    e = epics.create(goal, "o/r")
    proposal = {
        "tickets": [
            {
                "key": "T1",
                "draft": Draft(
                    title="Retrieve tasks",
                    requirement="Expose a read-only task retrieval endpoint",
                    acceptance_criteria=["Returns HTTP 200 with stored tasks"],
                ).model_dump(),
            }
        ],
        "risks": [
            {
                "failure": "Stored data changes during reads",
                "mitigation": "Read a locked snapshot",
                "verification": "Assert reads do not mutate tasks",
                "owner": "Engineer",
            }
        ],
    }
    epics.change(e["id"], 1, "edit", goal, proposal)
    epics.change(e["id"], 2, "ready")
    epics.change(e["id"], 2, "approve", confirmed=True)
    approved = epics.materialize(e["id"], 2)
    i = store.get(approved["items"][0])
    first = store.handoff(i["id"], 1)
    assert store.handoff(i["id"], 1)["id"] == first["id"]
    async with await WorkflowEnvironment.start_local(
        ui=False, dev_server_existing_path=os.environ.get("TEMPORAL_CLI")
    ) as env:
        with (
            patch("sdlc_platform.tickets.broker.profile", lambda: {"repository": "o/r"}),
            patch.object(
                engine,
                "runner_health",
                lambda: {"ready": True, "model_catalog": {"defaults": {}}, "model_config": {}},
            ),
            patch.object(engine, "get_model_profile", lambda: {"selection": {}}),
            patch.object(engine, "resolve_selection", lambda *a: {"roles": {}, "prompt_version": "fixture"}),
        ):
            async with Worker(
                env.client,
                task_queue="sdlc-live",
                workflows=[fixture.LiveWorkflow],
                activities=[fixture.persist, intake_fixture.prepare],
            ):
                await engine.dispatch_one(env.client)
                h = env.client.get_workflow_handle(first["id"])
                snapshot = await fixture.wait(h, "awaiting_plan_approval")
                assert snapshot["backlog_item_id"] == i["id"] and snapshot["approved_revision"] == 1
                assert (
                    snapshot["merge_policy"]["mode"] == "manual"
                    and not snapshot["approved_plan"]
                    and not fixture.CALLS
                )
                await fixture.act(h, snapshot, action="cancel")
                assert (await h.result())["state"] == "cancelled"
    print(
        "PASS epic pre-mortem approval, atomic ticket materialization, duplicate direct handoff, PostgreSQL dispatch, run traceability, human plan gate and manual merge; no paid calls"
    )


if __name__ == "__main__":
    asyncio.run(main())

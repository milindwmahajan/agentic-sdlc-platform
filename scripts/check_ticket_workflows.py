"""Real PostgreSQL + Temporal intake dispatch; all provider/model work is faked.
Requires TICKET_TEST_DATABASE_URL referencing a disposable database.
"""

import asyncio
import os
from unittest.mock import patch

import check_live_workflows as fixture
from sdlc_platform.storage import connection, migrate
from sdlc_platform.tickets import engine, store
from sdlc_platform.tickets.models import ExternalTicket, ticket
from sdlc_platform.tickets.workflow import TicketOperationWorkflow
from temporalio import activity
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Worker

PREPARED = []


@activity.defn(name="live_prepare")
async def prepare(request: dict):
    PREPARED.append(request)
    result = await fixture.prepare(request)
    result["context"]["merge_policy"] = request["_merge_policy"]
    result["context"]["external_ticket"] = request["_external_ticket"]
    return result


@activity.defn(name="ticket_operation")
async def ticket_operation(request: dict):
    return {"issues": [], "paid_calls": 0}


async def main():
    os.environ["DATABASE_URL"] = os.environ["TICKET_TEST_DATABASE_URL"]
    migrate()
    with connection() as c:
        c.execute(
            "TRUNCATE ticket_config,ticket_intakes,external_tickets,webhook_inbox,live_run_slot,run_snapshots"
        )
    store.save_config(
        {"mode": "auto_plan_on_ready_label", "trigger_label": "ready-for-ai", "poll_interval": 60}, 0
    )
    t = ticket(
        "github",
        42,
        "#42",
        "Filter task status",
        "## Requirement\nFilter tasks by status.\n## Acceptance Criteria\n- Return only matching tasks.",
        ["ready-for-ai"],
        "https://github.com/o/r/issues/42",
        "2026-12-03T10:00:00Z",
        "o/r",
    )
    first = store.observe(t, "poll")
    assert store.observe(t, "webhook")["outcome"] == "duplicate_ticket"
    async with await WorkflowEnvironment.start_local(
        ui=False, dev_server_existing_path=os.environ.get("TEMPORAL_CLI")
    ) as env:

        def worker():
            return Worker(
                env.client,
                task_queue="sdlc-live",
                workflows=[fixture.LiveWorkflow, TicketOperationWorkflow],
                activities=[fixture.persist, prepare, ticket_operation],
            )

        with (
            patch.object(engine, "fresh_ticket", lambda value: ExternalTicket(**value)),
            patch.object(
                engine,
                "runner_health",
                lambda: {"ready": True, "model_catalog": {"defaults": {}}, "model_config": {}},
            ),
            patch.object(engine, "get_model_profile", lambda: {"selection": {}}),
            patch.object(engine, "resolve_selection", lambda *a: {"roles": {}, "prompt_version": "fixture"}),
        ):
            async with worker():
                result = await env.client.execute_workflow(
                    TicketOperationWorkflow.run,
                    {"action": "browse"},
                    id="browse-fixture",
                    task_queue="sdlc-live",
                )
                assert result["paid_calls"] == 0
                await engine.dispatch_one(env.client)
                handle = env.client.get_workflow_handle(first["id"])
                snapshot = await fixture.wait(handle, "awaiting_plan_approval")
                assert snapshot["merge_policy"]["mode"] == "manual" and not snapshot["approved_plan"]
                assert len(PREPARED) == 1 and not fixture.CALLS
                # Emulate process death after Temporal accepted start but before inbox acknowledgement.
                with connection() as c:
                    c.execute(
                        "UPDATE ticket_intakes SET status='dispatching',lease_until=NULL WHERE id=%s",
                        (first["id"],),
                    )
                await engine.dispatch_one(env.client)
                assert len(PREPARED) == 1 and store.list_intakes()[0]["status"] == "started"
            async with worker():
                snapshot = await fixture.wait(handle, "awaiting_plan_approval")
                assert snapshot["merge_policy"]["mode"] == "manual" and len(PREPARED) == 1
                await fixture.act(handle, snapshot, action="cancel")
                assert (await handle.result())["state"] == "cancelled"
        print(
            "PASS ticket read workflow, PostgreSQL dispatch, webhook/poll dedup, manual merge, human approval stop, ambiguous-start reconciliation and worker restart"
        )


if __name__ == "__main__":
    asyncio.run(main())

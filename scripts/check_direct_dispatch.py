"""Real PostgreSQL outbox → Temporal → human plan gate, using fixture activities only."""

import asyncio
import os
from uuid import uuid4

import check_live_workflows as fixture
from sdlc_platform import dispatch
from sdlc_platform.storage import connection, migrate
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Worker


async def main():
    os.environ["DATABASE_URL"] = os.environ["TICKET_TEST_DATABASE_URL"]
    migrate()
    with connection() as c:
        c.execute("TRUNCATE live_dispatch_outbox,live_run_slot,repository_run_slots,run_snapshots")
    key = "direct-test-" + str(uuid4())
    payload = {
        "title": "Durable dispatch",
        "requirement": "successful requirement",
        "criteria": ["Expected behavior"],
        "_request_digest": "fixture-digest",
    }
    assert dispatch.enqueue(key, "fixture-digest", payload)
    async with (
        await WorkflowEnvironment.start_local(
            ui=False, dev_server_existing_path=os.environ.get("TEMPORAL_CLI")
        ) as env,
        Worker(
            env.client,
            task_queue="sdlc-live",
            workflows=[fixture.LiveWorkflow],
            activities=[fixture.persist, fixture.prepare],
        ),
    ):
        await dispatch.dispatch_one(env.client, key)
        handle = env.client.get_workflow_handle(key)
        snapshot = await fixture.wait(handle, "awaiting_plan_approval")
        assert snapshot["request_digest"] == "fixture-digest"
        assert dispatch.get(key)["status"] == "started"
        assert dispatch.enqueue(key, "fixture-digest", {**payload, "title": "Ignored replacement"})
        assert dispatch.get(key)["payload"]["title"] == "Durable dispatch"
        await dispatch.dispatch_one(env.client, key)
        assert (await handle.query("snapshot"))["state"] == "awaiting_plan_approval"
        await handle.cancel()
    print(
        "PASS durable direct dispatch, frozen retries, same workflow ID, human approval gate; zero provider calls"
    )


if __name__ == "__main__":
    asyncio.run(main())

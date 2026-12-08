"""Real PostgreSQL + Temporal recovery dispatch with fake GitHub/model/sandbox activities."""

import asyncio
import os
from uuid import uuid4

import check_live_workflows as fixture
from sdlc_platform.domain import digest
from sdlc_platform.prs import service, store
from sdlc_platform.storage import connection, migrate
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Worker


async def main():
    os.environ["DATABASE_URL"] = os.environ["TICKET_TEST_DATABASE_URL"]
    migrate()
    with connection() as conn:
        conn.execute("TRUNCATE pr_recoveries,pr_observations,live_run_slot,run_snapshots")
    request = {
        "title": "Recover stale branch",
        "requirement": "Recover approved feature",
        "criteria": ["Preserve main behavior"],
        "_merge_policy": {"mode": "manual", "revision": 0},
        "_recovery": {"parent_id": "original", "branch": "codex/original", "head": "old", "base": "new"},
    }
    request["_request_digest"] = digest(request)
    run_id = "live-" + str(uuid4())
    store.enqueue("original", {"head": "old", "base": "new"}, request, run_id)
    async with await WorkflowEnvironment.start_local(
        ui=False, dev_server_existing_path=os.environ.get("TEMPORAL_CLI")
    ) as env:

        def worker():
            return Worker(
                env.client,
                task_queue="sdlc-live",
                workflows=[fixture.LiveWorkflow],
                activities=[
                    fixture.persist,
                    fixture.prepare,
                    fixture.discuss,
                    fixture.implement,
                    fixture.preflight,
                    fixture.repair,
                    fixture.test_author,
                    fixture.test_repair,
                    fixture.seal,
                    fixture.tests,
                    fixture.review,
                    fixture.publish,
                    fixture.merge_check,
                    fixture.merge_execute,
                ],
            )

        async with worker():
            await service.dispatch(env.client)
            handle = env.client.get_workflow_handle(run_id)
            snap = await fixture.wait(handle, "awaiting_plan_approval")
            assert not snap["evidence"] and not snap["approved_plan"] and snap["spent"] == 1
            assert not fixture.CALLS
        # Replay an unacknowledged durable start after worker replacement.
        with connection() as conn:
            conn.execute("UPDATE pr_recoveries SET started=false")
        async with worker():
            await service.dispatch(env.client)
            assert not store.pending()
            snap = await fixture.wait(handle, "awaiting_plan_approval")
            await fixture.act(handle, snap)
            result = await handle.result()
            assert result["state"] == "pr_opened" and len(result["evidence"]) == 5
            assert all(e["candidate"] == fixture.CANDIDATE for e in result["evidence"])
            assert fixture.CALLS.count(("Recover approved feature", "publish")) == 1
        print(
            "PASS durable recovery dispatch, ambiguous-start reconciliation, worker restart, fresh approval/evidence, manual merge"
        )


if __name__ == "__main__":
    asyncio.run(main())

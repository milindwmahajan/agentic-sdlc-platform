"""Actual Temporal execution tests; temporary dev server, in-memory projection fixture.

Does not test PostgreSQL/Compose and does not access models or repositories.
"""

import asyncio
import os
from uuid import uuid4

from sdlc_platform.activities import simulated_check
from sdlc_platform.workflow import SimulationWorkflow
from temporalio import activity
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Worker

SNAPSHOTS = {}


@activity.defn(name="persist")
async def persist_fixture(value: dict):
    SNAPSHOTS[value["id"]] = value


async def wait(handle, state):
    for _ in range(120):
        value = await handle.query("snapshot")
        if value.get("state") == state:
            return value
        await asyncio.sleep(0.1)
    raise AssertionError((state, value))


async def act(handle, state, action, **extra):
    return await handle.execute_update(
        "act", {"command_id": str(uuid4()), "expected_revision": state["revision"], "action": action, **extra}
    )


async def start(client, scenario="success", budget=20):
    handle = await client.start_workflow(
        SimulationWorkflow.run,
        {
            "title": "Temporal test " + scenario,
            "requirement": "Validate control plane behavior.",
            "criteria": ["Required evidence matches candidate"],
            "scenario": scenario,
            "budget": budget,
        },
        id="test-" + str(uuid4()),
        task_queue="sdlc-workflow-test",
    )
    return handle, await wait(handle, "awaiting_plan_approval")


async def scenario_test(client, scenario, expected):
    handle, state = await start(client, scenario)
    bad = await act(handle, state, "approve_plan", plan_digest="wrong")
    assert bad["status"] == "rejected"
    result = await act(handle, state, "approve_plan", plan_digest=state["plan_digest"])
    assert result["status"] == "applied"
    state = await wait(handle, expected)
    if expected == "ready_for_review":
        assert len(state["evidence"]) == 4
        await act(handle, state, "accept_review", candidate=state["candidate"])
        result = await handle.result()
        assert result["state"] == "reviewed"
    else:
        result = await act(handle, state, "accept_review", candidate=state["candidate"])
        assert result["status"] == "rejected"
        await act(handle, state, "cancel")
        assert (await handle.result())["state"] == "cancelled"
    print("PASS actual Temporal scenario:", scenario, flush=True)


async def main():
    async with await WorkflowEnvironment.start_local(
        ui=False, dev_server_existing_path=os.environ.get("TEMPORAL_CLI")
    ) as env:

        def worker():
            return Worker(
                env.client,
                task_queue="sdlc-workflow-test",
                workflows=[SimulationWorkflow],
                activities=[persist_fixture, simulated_check],
            )

        async with worker():
            await asyncio.gather(
                *[
                    scenario_test(env.client, s, outcome)
                    for s, outcome in [
                        ("success", "ready_for_review"),
                        ("repair", "ready_for_review"),
                        ("blocked", "needs_attention"),
                        ("empty_tests", "needs_attention"),
                    ]
                ]
            )
            h, s = await start(env.client, budget=1)
            await act(h, s, "approve_plan", plan_digest=s["plan_digest"])
            s = await wait(h, "needs_attention")
            assert s["spent"] == 0
            await act(h, s, "cancel")
            await h.result()
            print("PASS actual Temporal budget gate", flush=True)
            h, old = await start(env.client)
            await act(h, old, "revise", requirement="A new approved requirement.", criteria=["New criterion"])
            s = await wait(h, "awaiting_plan_approval")
            assert s["generation"] == 2
            assert (await act(h, old, "approve_plan", plan_digest=old["plan_digest"]))["status"] == "rejected"
            await act(h, s, "approve_plan", plan_digest=s["plan_digest"])
            s = await wait(h, "implementing")
            await act(h, s, "cancel")
            final = await h.result()
            assert final["state"] == "cancelled" and not final["evidence"]
            print("PASS actual Temporal requirement invalidation and cancellation", flush=True)
            restart_handle, s = await start(env.client)
            await act(restart_handle, s, "approve_plan", plan_digest=s["plan_digest"])
            await wait(restart_handle, "implementing")
        # Workflow remains in the same Temporal service while the worker is replaced.
        async with worker():
            s = await wait(restart_handle, "ready_for_review")
            assert s["spent"] == 6 and len(s["evidence"]) == 4
            await act(restart_handle, s, "accept_review", candidate=s["candidate"])
            assert (await restart_handle.result())["state"] == "reviewed"
            print("PASS worker replacement and replay without duplicate budget charge", flush=True)


if __name__ == "__main__":
    asyncio.run(main())

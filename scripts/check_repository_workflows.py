"""Real DB/Temporal: two repositories dispatch independently with frozen policy and human approval."""

import asyncio
import os
from unittest.mock import patch

import check_live_workflows as fixture
from sdlc_platform.repositories import store as repositories
from sdlc_platform.repositories.context import for_slug, selected
from sdlc_platform.repositories.models import RepositoryInput
from sdlc_platform.storage import connection, migrate
from sdlc_platform.tickets import engine, store
from sdlc_platform.tickets.models import ExternalTicket, ticket
from temporalio import activity
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Worker


@activity.defn(name="live_prepare")
async def prepare(request):
    result = await fixture.prepare(request)
    result["context"]["profile"] = request["_repository_profile"]
    result["context"]["merge_policy"] = request["_merge_policy"]
    result["context"]["external_ticket"] = request["_external_ticket"]
    assert request["_repository_profile"]["repository"] == request["_external_ticket"]["repository"]
    return result


async def main():
    os.environ["DATABASE_URL"] = os.environ["TICKET_TEST_DATABASE_URL"]
    migrate()
    with connection() as c:
        c.execute(
            "TRUNCATE repositories,repository_run_slots,repository_intake_config,live_run_slot,ticket_config,ticket_intakes,external_tickets,webhook_inbox,run_snapshots"
        )
    migrate()
    ids = []
    for slug in ("team/one", "team/two"):
        repositories.save(RepositoryInput(slug=slug, display_name=slug).model_dump())
        repositories.doctor_result(
            slug, 1, {"ready": True}, {"id": "python-pytest-ruff", "baseline_tests": 1}
        )
        with for_slug(slug, ready=True):
            t = ticket(
                "github",
                42,
                "#42",
                "Filter tasks",
                "## Requirement\nFilter the tasks.\n## Acceptance Criteria\n- Return matching tasks only.",
                [],
                f"https://github.com/{slug}/issues/42",
                "2026-12-03T10:00:00Z",
                slug,
            )
            ids.append(store.observe(t, "manual")["id"])
    assert ids[0] != ids[1]

    def fresh(value):
        assert selected() == value["repository"]
        return ExternalTicket(**value)

    async with await WorkflowEnvironment.start_local(
        ui=False, dev_server_existing_path=os.environ.get("TEMPORAL_CLI")
    ) as env:
        with (
            patch.object(engine, "fresh_ticket", fresh),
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
                activities=[fixture.persist, prepare, fixture.discuss],
            ):
                await asyncio.gather(engine.dispatch_one(env.client), engine.dispatch_one(env.client))
                snapshots = [
                    await fixture.wait(env.client.get_workflow_handle(id), "awaiting_plan_approval")
                    for id in ids
                ]
                assert {s["repository"] for s in snapshots} == {"team/one", "team/two"}
                assert all(s["approved_plan"] is None and not s["evidence"] for s in snapshots)
                with connection() as c:
                    assert c.execute("SELECT count(*) FROM repository_run_slots").fetchone()[0] == 2
                for id, s in zip(ids, snapshots, strict=True):
                    handle = env.client.get_workflow_handle(id)
                    await fixture.act(handle, s, action="cancel")
                    assert (await handle.result())["state"] == "cancelled"
    print(
        "PASS two-repository concurrent dispatch, distinct issue identities, frozen policy, isolated slots, human approval gates"
    )


if __name__ == "__main__":
    asyncio.run(main())

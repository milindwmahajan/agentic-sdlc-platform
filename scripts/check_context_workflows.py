"""Temporal + PostgreSQL commit-bound retrieval integration, no model calls."""

import asyncio
import os
from datetime import timedelta
from uuid import uuid4

from temporalio import activity, workflow
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Worker

with workflow.unsafe.imports_passed_through():
    from sdlc_platform import retrieval
    from sdlc_platform.storage import migrate


@activity.defn
async def retrieve(request):
    def run():
        repository, sha, files = request["repository"], request["sha"], request["files"]
        retrieval.index(repository, sha, files)
        return retrieval.search(repository, sha, files, "create", path="src/app.py", symbol="create")

    return await asyncio.to_thread(run)


@workflow.defn
class ContextWorkflow:
    @workflow.run
    async def run(self, request):
        first = await workflow.execute_activity(
            retrieve, request, start_to_close_timeout=timedelta(seconds=20)
        )
        second = await workflow.execute_activity(
            retrieve, request, start_to_close_timeout=timedelta(seconds=20)
        )
        assert first == second
        return first


async def main():
    os.environ["DATABASE_URL"] = os.environ["TICKET_TEST_DATABASE_URL"]
    os.environ.pop("SDLC_PAID_EMBEDDINGS", None)
    migrate()
    async with await WorkflowEnvironment.start_local() as env:  # noqa: SIM117 -- worker requires the started environment
        async with Worker(
            env.client, task_queue="context-check", workflows=[ContextWorkflow], activities=[retrieve]
        ):
            results = await asyncio.gather(
                *[
                    env.client.execute_workflow(
                        ContextWorkflow.run,
                        {
                            "repository": f"context-{uuid4().hex}/repo",
                            "sha": char * 40,
                            "files": {"src/app.py": f'def create():\n    return "{char}"\n'},
                        },
                        id=uuid4().hex,
                        task_queue="context-check",
                    )
                    for char in ["a", "b"]
                ]
            )
            assert results[0][0]["commit_sha"] == "a" * 40
            assert results[1][0]["commit_sha"] == "b" * 40
            assert results[0][0]["repository_id"] != results[1][0]["repository_id"]
    print(
        "PASS real Temporal + PostgreSQL retrieval: concurrent repository/commit isolation and idempotent repeated activities"
    )


if __name__ == "__main__":
    asyncio.run(main())

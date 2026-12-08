"""Read-only local worker health probe."""

import asyncio
import os

from temporalio.api.enums.v1 import TaskQueueType
from temporalio.api.taskqueue.v1 import TaskQueue
from temporalio.api.workflowservice.v1 import DescribeTaskQueueRequest
from temporalio.client import Client


async def main():
    client = await Client.connect(os.environ.get("TEMPORAL_ADDRESS", "temporal:7233"))
    response = await client.workflow_service.describe_task_queue(
        DescribeTaskQueueRequest(
            namespace="default",
            task_queue=TaskQueue(name=os.environ.get("HEALTH_TASK_QUEUE", "sdlc-simulation")),
            task_queue_type=TaskQueueType.TASK_QUEUE_TYPE_WORKFLOW,
        )
    )
    if not response.pollers:
        raise RuntimeError("No task queue poller")


if __name__ == "__main__":
    asyncio.run(main())

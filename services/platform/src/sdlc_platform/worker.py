import asyncio
import os

from temporalio.client import Client
from temporalio.worker import Worker

from .activities import persist, simulated_check
from .workflow import SimulationWorkflow


async def main():
    client = await Client.connect(os.environ.get("TEMPORAL_ADDRESS", "temporal:7233"))
    async with Worker(
        client,
        task_queue="sdlc-simulation",
        workflows=[SimulationWorkflow],
        activities=[persist, simulated_check],
    ):
        await asyncio.Event().wait()


if __name__ == "__main__":
    asyncio.run(main())

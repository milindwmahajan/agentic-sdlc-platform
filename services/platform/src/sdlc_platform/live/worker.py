"""Dedicated privileged broker; repository code only executes in disposable sandboxes."""

import asyncio
import os
from concurrent.futures import ThreadPoolExecutor

from temporalio import activity
from temporalio.client import Client
from temporalio.worker import Worker

from ..backlog.worker import backlog_loop
from ..prs.service import reconciliation_loop
from ..storage import prune_diagnostics, runner_health, save_diagnostic, save_snapshot
from ..tickets.broker import ticket_operation
from ..tickets.engine import intake_loop
from ..tickets.workflow import TicketOperationWorkflow
from . import diagnostics, tracing
from .activities import (
    live_discuss_plan,
    live_implement,
    live_merge_capability,
    live_merge_check,
    live_merge_execute,
    live_preflight,
    live_prepare,
    live_publish,
    live_repair,
    live_review,
    live_seal,
    live_test_author,
    live_test_repair,
    live_tests,
)
from .catalog import model_catalog, provider_availability_map
from .merge_workflow import MergeCapabilityWorkflow
from .model_probe import ModelProbeWorkflow
from .models import configuration
from .policy import GateError, profile
from .probe_activities import live_probe_model_json, live_probe_provider
from .sandbox import image_id
from .workflow import LiveWorkflow


def readiness():
    missing = [k for k in ["LIVE_GITHUB_TOKEN", "LIVE_SANDBOX_IMAGE"] if not os.environ.get(k)]
    if missing:
        return {"ready": False, "reason": "Configure locally: " + ", ".join(missing)}
    try:
        try:
            catalog = model_catalog()
            config = configuration()
        except GateError as exc:
            return {"ready": False, "model_unavailable": True, "reason": str(exc)}
        if not any(option["available"] for option in catalog["options"]):
            return {
                "ready": False,
                "model_unavailable": True,
                "reason": "Configure a provider key for at least one approved model",
            }
        image_id()
        from ..repositories.context import scope
        from ..stacks import PYTHON, list_adapters

        stack_runtimes: dict[str, str] = {}
        for spec in list_adapters():
            if spec.id == PYTHON:
                stack_runtimes[spec.id] = "ok"
            elif os.environ.get(spec.image_env_var):
                try:
                    with scope({"stack_adapter": spec.id}):
                        image_id()
                    stack_runtimes[spec.id] = "ok"
                except GateError:
                    stack_runtimes[spec.id] = "unavailable"
            else:
                stack_runtimes[spec.id] = "not_configured"
        from ..operations import disk

        runtime_disk = disk()
        host_disk = (
            disk(os.environ["SDLC_HOST_DISK_PROBE"])
            if os.environ.get("SDLC_HOST_DISK_PROBE")
            else {"status": "unknown"}
        )
        blocked = "blocked" in (runtime_disk["status"], host_disk["status"])
        warning = "warning" in (runtime_disk["status"], host_disk["status"])
        return {
            "ready": not blocked,
            "disk_status": "blocked" if blocked else "warning" if warning else runtime_disk["status"],
            "sandbox": "ok",
            "stack_runtimes": stack_runtimes,
            "runtime_disk": runtime_disk,
            "host_disk": host_disk,
            "tracing": tracing.status_summary(),
            "repository": profile()["repository"],
            "model": os.environ.get("LIVE_MODEL") or config["roles"]["planner"]["model"],
            "model_config": config,
            "model_catalog": catalog,
            "provider_availability": provider_availability_map(),
            "reason": "Less than 2 GiB free disk space. Free space on the host or runner before starting paid work."
            if blocked
            else "Configured. GitHub access and baseline are checked when a run starts.",
        }
    except GateError as exc:
        return {"ready": False, "reason": str(exc)}
    except OSError:
        return {"ready": False, "reason": "Disk probe is unavailable; inspect the host-disk mount"}


@activity.defn(name="persist")
async def live_persist(snapshot: dict) -> None:
    await asyncio.to_thread(save_snapshot, snapshot)
    await asyncio.to_thread(tracing.sync_snapshot_feedback, snapshot)


async def heartbeat():
    tick = 0
    while True:
        if tick % 4 == 0:
            try:
                await asyncio.to_thread(prune_diagnostics)
            except Exception:  # noqa: BLE001 -- retention failure must not stop readiness
                diagnostics.emit("diagnostic_retention_failed")
        tick += 1
        await asyncio.to_thread(runner_health, await asyncio.to_thread(readiness))
        await asyncio.sleep(15)


async def main():
    diagnostics.configure(save_diagnostic)
    client = await Client.connect(os.environ.get("TEMPORAL_ADDRESS", "temporal:7233"))
    with ThreadPoolExecutor(max_workers=2) as executor:
        async with Worker(
            client,
            task_queue="sdlc-live",
            workflows=[LiveWorkflow, MergeCapabilityWorkflow, ModelProbeWorkflow, TicketOperationWorkflow],
            activities=[
                live_persist,
                ticket_operation,
                live_prepare,
                live_discuss_plan,
                live_preflight,
                live_repair,
                live_implement,
                live_test_author,
                live_test_repair,
                live_seal,
                live_tests,
                live_review,
                live_publish,
                live_merge_capability,
                live_merge_check,
                live_merge_execute,
                live_probe_provider,
                live_probe_model_json,
            ],
            activity_executor=executor,
            max_concurrent_activities=2,
        ):
            await asyncio.gather(
                heartbeat(), intake_loop(client), backlog_loop(), reconciliation_loop(client)
            )


if __name__ == "__main__":
    asyncio.run(main())

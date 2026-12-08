"""Durable Temporal workflow for provider model discovery and JSON probes."""

from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy


@workflow.defn
class ModelProbeWorkflow:
    @workflow.run
    async def run(self, request: dict) -> dict:
        activity_name = (
            "live_probe_model_json" if request.get("action") == "json_smoke" else "live_probe_provider"
        )
        return await workflow.execute_activity(
            activity_name,
            request,
            start_to_close_timeout=timedelta(seconds=60),
            retry_policy=RetryPolicy(maximum_attempts=1),
        )

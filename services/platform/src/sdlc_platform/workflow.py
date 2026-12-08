import asyncio
from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy

with workflow.unsafe.imports_passed_through():
    from .domain import (
        Conflict,
        command,
        digest,
        event,
        new_state,
        public_state,
        reserve,
        settle,
        verification_passes,
    )


@workflow.defn
class SimulationWorkflow:
    def __init__(self):
        self.s = None
        self.lock = asyncio.Lock()

    def stamp(self):
        return workflow.now().isoformat()

    async def persist(self):
        await workflow.execute_activity(
            "persist",
            public_state(self.s),
            start_to_close_timeout=timedelta(seconds=15),
            retry_policy=RetryPolicy(maximum_attempts=3),
        )

    @workflow.query
    def snapshot(self) -> dict:
        return public_state(self.s) if self.s else {}

    @workflow.update
    async def act(self, cmd: dict) -> dict:
        async with self.lock:
            try:
                result = command(self.s, cmd, self.stamp())
            except Conflict as exc:
                return {"status": "rejected", "reason": str(exc)}
            await self.persist()
            return result

    async def step(self, state, message):
        event(self.s, state, message, self.stamp())
        await self.persist()

    @workflow.run
    async def run(self, request: dict) -> dict:
        self.s = new_state(workflow.info().workflow_id, request)
        event(
            self.s,
            "planning",
            "Simulation started. Real providers and repository access are disabled.",
            self.stamp(),
        )
        await self.persist()
        while self.s["state"] not in {"cancelled", "reviewed", "expired"}:
            if self.s["state"] == "planning":
                async with self.lock:
                    self.s["plan"] = [
                        "Implement: " + self.s["requirement"],
                        *["Verify acceptance: " + c for c in self.s["criteria"]],
                        "Run independent code/security checks and unit/regression fixtures.",
                        "Stop for human review; external PR and merge are disabled.",
                    ]
                    self.s["plan_digest"] = digest(
                        {"generation": self.s["generation"], "plan": self.s["plan"]}
                    )
                    await self.step(
                        "awaiting_plan_approval", "Plan prepared. Waiting for explicit owner approval."
                    )
            elif self.s["state"] == "queued":
                async with self.lock:
                    gen = self.s["generation"]
                    operation = f"{gen}:implementation"
                    if not reserve(self.s, operation, 2):
                        await self.step(
                            "needs_attention", "Simulation budget insufficient for implementation."
                        )
                        continue
                    await self.step(
                        "implementing", "Implementation fixture running. No source files are being modified."
                    )
                await workflow.sleep(2)
                async with self.lock:
                    settle(self.s, operation)
                    if self.s["generation"] != gen or self.s["state"] != "implementing":
                        await self.persist()
                        continue
                    self.s["candidate"] = f"sim-{gen}-{self.s['cycle']}"
                    await self.step(
                        "verifying", "Candidate fixture ready. Independent fixture checks scheduled."
                    )
            elif self.s["state"] == "verifying":
                async with self.lock:
                    gen, candidate = self.s["generation"], self.s["candidate"]
                    operation = f"{gen}:verification:{self.s['cycle']}"
                    if not reserve(self.s, operation, 4):
                        await self.step(
                            "needs_attention", "Simulation budget insufficient for all required checks."
                        )
                        continue
                    args = {
                        "scenario": self.s["scenario"],
                        "candidate": candidate,
                        "generation": gen,
                        "cycle": self.s["cycle"],
                    }
                await workflow.sleep(2)
                results = await asyncio.gather(
                    *[
                        workflow.execute_activity(
                            "simulated_check",
                            {**args, "kind": kind},
                            start_to_close_timeout=timedelta(seconds=10),
                            retry_policy=RetryPolicy(maximum_attempts=3),
                        )
                        for kind in ["code_review", "security_review", "unit_tests", "regression_tests"]
                    ]
                )
                async with self.lock:
                    settle(self.s, operation)
                    if self.s["generation"] != gen or self.s["state"] != "verifying":
                        await self.persist()
                        continue
                    self.s["evidence"] = results
                    if verification_passes(self.s):
                        await self.step(
                            "ready_for_review", "All required fixture checks passed. Human review required."
                        )
                    elif self.s["scenario"] == "repair" and self.s["cycle"] < 3:
                        await self.step(
                            "repairing", "Regression fixture failed. A bounded simulated repair is scheduled."
                        )
                    else:
                        await self.step(
                            "needs_attention",
                            "Verification blocked. Failed or empty checks cannot authorize completion.",
                        )
            elif self.s["state"] == "repairing":
                gen = self.s["generation"]
                await workflow.sleep(2)
                async with self.lock:
                    if gen == self.s["generation"] and self.s["state"] == "repairing":
                        self.s["cycle"] += 1
                        self.s["candidate"] = f"sim-{gen}-{self.s['cycle']}"
                        self.s["evidence"] = []
                        await self.step(
                            "verifying",
                            "New simulated candidate. Previous verification evidence invalidated.",
                        )
            else:
                previous = self.s["state"]
                try:
                    await workflow.wait_condition(
                        lambda previous=previous: self.s["state"] != previous, timeout=timedelta(days=7)
                    )
                except TimeoutError:
                    async with self.lock:
                        await self.step("expired", "Simulation expired after seven days without a decision.")
        await workflow.wait_condition(workflow.all_handlers_finished)
        await self.persist()
        return public_state(self.s)

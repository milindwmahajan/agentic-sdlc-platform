"""Live pilot orchestration: bounded calls, version-bound approval, no automatic merge."""

import asyncio
from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError, ApplicationError

with workflow.unsafe.imports_passed_through():
    from ..domain import digest, event, new_state, public_state
    from ..stacks import adapter, is_test
    from .policy import acceptance_repair_failures, verify_evidence
    from .repair_context import REPAIR_TEST_CHECKS, stalled_repair
    from .task_contracts import approval_digest


def compact_candidate(value):
    """Send large candidate trees once, preserving exact path set and order."""
    base = value.get("context", {}).get("files")
    files = value.get("files")
    if not base or not files or sum(len(v) for v in files.values()) < 128_000:
        return value
    return {
        **value,
        "files": {k: None if base.get(k) == v else v for k, v in files.items()},
        "_base_references": True,
    }


class StopRun(Exception):
    pass


@workflow.defn
class LiveWorkflow:
    def __init__(self):
        self.s = None
        self.compact_inputs = False
        self.retry_authorized = False
        self.cancel_requested = False
        self.reserve_verification = False
        self.pending_discussion = None
        self.manual_merge_requested = False
        self.lock = asyncio.Lock()

    @workflow.query
    def snapshot(self) -> dict:
        return public_state(self.s) if self.s else {}

    async def persist(self):
        await workflow.execute_activity(
            "persist",
            public_state(self.s),
            start_to_close_timeout=timedelta(seconds=15),
            retry_policy=RetryPolicy(maximum_attempts=3),
        )

    async def step(self, state: str, message: str):
        event(self.s, state, message, workflow.now().isoformat())
        await self.persist()

    @workflow.update
    async def act(self, cmd: dict) -> dict:
        async with self.lock:
            key, fingerprint = cmd["command_id"], digest(cmd)
            old = self.s["commands"].get(key)
            if old:
                return (
                    old["result"]
                    if old["digest"] == fingerprint
                    else {"status": "rejected", "reason": "Command key reused with different input"}
                )
            if len(self.s["commands"]) >= 30 or cmd["expected_revision"] != self.s["revision"]:
                return {"status": "rejected", "reason": "Run changed or command limit reached; refresh"}
            if cmd["action"] == "approve_plan" and self.s["state"] == "awaiting_plan_approval":
                if cmd.get("plan_digest") != self.s["plan_digest"]:
                    return {"status": "rejected", "reason": "Approval does not match this plan"}
                if self.s.get("questions"):
                    return {"status": "rejected", "reason": "Answer the blocking planner questions first"}
                self.s["approved_plan"] = self.s["plan_digest"]
                self.s["plan_approval"] = {
                    "digest": self.s["plan_digest"],
                    "actor": cmd.get("actor"),
                    "timestamp": workflow.now().isoformat(),
                    "revision": self.s["revision"],
                }
                await self.step("queued", "Owner approved this requirement, base, policy, and plan.")
            elif cmd["action"] == "discuss_plan" and self.s["state"] == "awaiting_plan_approval":
                if not self.s.get("discussion_enabled"):
                    return {"status": "rejected", "reason": "Start a new run to use plan discussion"}
                if cmd.get("plan_digest") != self.s["plan_digest"]:
                    return {"status": "rejected", "reason": "Plan changed; refresh before sending"}
                message = cmd.get("message", "").strip()
                if not message or len(message) > 2000:
                    return {"status": "rejected", "reason": "Message must contain 1–2000 characters"}
                if self.s["discussion_spent"] >= self.s["discussion_budget"]:
                    return {
                        "status": "rejected",
                        "reason": "Discussion limit reached; start a new run for more changes",
                    }
                self.s["approved_plan"] = None
                self.pending_discussion = message
                self.s["discussion"].append(
                    {
                        "role": "owner",
                        "message": message,
                        "version": self.s["generation"],
                        "timestamp": workflow.now().isoformat(),
                    }
                )
                await self.step("discussing_plan", "Planner is responding. Implementation remains paused.")
            elif cmd["action"] == "retry_reviews" and self.s["state"] == "awaiting_review_retry":
                if cmd.get("candidate") != self.s["candidate"] or cmd.get("confirmed") is not True:
                    return {"status": "rejected", "reason": "Confirm paid review of the current candidate"}
                self.s["retry_authorization"] = {
                    "candidate": cmd["candidate"],
                    "actor": cmd.get("actor"),
                    "revision": self.s["revision"],
                    "roles": self.s.pop("pending_reviews"),
                }
                await self.step("verifying", "Owner authorized one retry of inconclusive reviews.")
                self.retry_authorized = True
            elif cmd["action"] == "require_manual_merge" and self.s["state"] == "awaiting_checks":
                self.manual_merge_requested = True
                self.s["manual_merge_requested"] = True
                await self.step(
                    "awaiting_checks",
                    "Owner requires manual merge; automatic merge authorization revoked for this run.",
                )
            elif cmd["action"] == "cancel" and self.s["state"] not in {
                "publishing",
                "merging",
                "merged",
                "merge_unconfirmed",
                "pr_opened",
                "needs_attention",
                "cancelled",
                "expired",
            }:
                self.cancel_requested = True
                await self.step(
                    "cancelling",
                    "Cancellation requested. Current bounded activity may finish; no next stage will start.",
                )
            else:
                return {
                    "status": "rejected",
                    "reason": "Action unavailable. Live revisions require a new run; publication cannot be cancelled mid-write.",
                }
            result = {"status": "applied", "revision": self.s["revision"], "state": self.s["state"]}
            self.s["commands"][key] = {"digest": fingerprint, "result": result}
            return result

    async def finish_merge(self, context, args):
        request = {
            **args,
            "context": context,
            "pr": self.s["pr"],
            "evidence": self.s["evidence"],
            "approved_plan": self.s["approved_plan"],
            "plan_digest": self.s["plan_digest"],
        }
        deadline = workflow.now() + timedelta(minutes=30)
        await self.step(
            "awaiting_checks",
            "PR published. Waiting for GitHub checks and merge eligibility; automatic merge is authorized.",
        )
        while workflow.now() < deadline:
            if self.manual_merge_requested:
                await self.step(
                    "pr_opened", "PR is ready for manual review; automatic merge was disabled for this run."
                )
                return
            result = await self.operation("live_merge_check", request)
            self.s["merge_check"] = result
            if self.manual_merge_requested:
                continue
            if result["status"] == "eligible":
                await self.step(
                    "merging",
                    "Rechecking the exact candidate, current policy and branch protection before merge.",
                )
                result = await self.operation("live_merge_execute", request)
            if result["status"] == "merged":
                self.s["merge_result"] = result
                await self.step(
                    "merged",
                    "GitHub merge confirmed. Deployment is owned by the repository pipeline and is not verified here.",
                )
                return
            await self.step(
                "awaiting_checks", result.get("reason", "GitHub checks or required approvals are pending")
            )
            try:
                await workflow.wait_condition(
                    lambda: self.cancel_requested or self.manual_merge_requested,
                    timeout=timedelta(seconds=30),
                )
            except TimeoutError:
                pass
        await self.step(
            "needs_attention",
            "Automatic merge timed out after 30 minutes. PR remains available for manual review; no blind merge retry.",
        )

    async def operation(self, name: str, value: dict, model_calls=0, attempts=1) -> dict:
        if self.cancel_requested:
            raise InterruptedError
        if self.s["spent"] + self.s["reserved"] + model_calls > self.s["budget"]:
            raise ValueError("Model call limit exhausted")
        record = None
        if "operations" in self.s and (model_calls or name in {"live_publish", "live_discuss_plan"}):
            operations = self.s["operations"]
            record = {
                "id": f"{self.s['id']}/{len(operations) + 1}",
                "activity": name,
                "role": value.get("kind"),
                "approval": self.s.get("approved_plan"),
                "request_digest": self.s.get("request_digest"),
                "candidate": self.s.get("candidate"),
                "calls": model_calls or int(name == "live_discuss_plan"),
                "budget": "discussion" if name == "live_discuss_plan" else "execution",
                "max_attempts": attempts,
                "outcome": "unconfirmed",
            }
            operations.append(record)
        self.s["reserved"] += model_calls
        await self.persist()
        if self.cancel_requested:
            self.s["reserved"] -= model_calls
            if record:
                record["outcome"] = "not_started"
            raise InterruptedError
        if self.compact_inputs:
            value = compact_candidate(value)
        try:
            result = await workflow.execute_activity(
                name,
                value,
                start_to_close_timeout=timedelta(minutes=10),
                schedule_to_close_timeout=timedelta(minutes=12),
                retry_policy=RetryPolicy(maximum_attempts=attempts),
            )
        except ActivityError as exc:
            # Only the single-attempt worker can certify a local rejection.
            # Timeouts and lost responses retain their original holds.
            if (
                record
                and record["calls"]
                and attempts == 1
                and isinstance(exc.cause, ApplicationError)
                and exc.cause.type == "StudioLocalModelBlockV1"
                and workflow.patched("local-model-block-v1")
            ):
                record["outcome"] = "blocked_locally"
                self.s["reserved"] -= model_calls
                if record["budget"] == "discussion":
                    self.s["discussion_spent"] -= 1
                self.s["stop_code"] = "local_model_block"
            raise
        self.s["reserved"] -= model_calls
        self.s["spent"] += model_calls
        if record:
            record["outcome"] = "rejected" if result.get("error") else "returned"
            record["usage_index"] = len(self.s["model_usage"]) if result.get("usage") else None
            if name == "live_publish":
                record["pr_number"] = result.get("number")
                # Preserve a successful external write even when cancellation races the response.
                self.s["pr"] = result
        if self.reserve_verification and result.get("error") and result.get("stop_code"):
            self.s["stop_code"] = result["stop_code"]
        if result.get("usage"):
            self.s["model_usage"].append(result["usage"])
        if self.cancel_requested:
            raise InterruptedError
        return result

    def set_plan(self, context):
        plan = context["plan"]
        self.s["plan"] = [
            *([f"Change type: {plan['change_kind']}"] if plan.get("change_kind") else []),
            *plan["steps"],
            *(
                [
                    "Each criterion requires a passing independent test. Manual-only criteria block publication."
                ]
                if context.get("criterion_policy")
                else []
            ),
            *["Decision: " + x for x in plan.get("decisions", [])],
            *["Risk: " + x for x in plan["risks"]],
            *[f"AC-{i + 1}: {x}" for i, x in enumerate(plan["acceptance_tests"])],
        ]
        self.s["questions"] = plan["questions"]
        self.s["plan_digest"] = approval_digest(context)
        self.s["plan_versions"].append(
            {
                "version": self.s["generation"],
                "plan": self.s["plan"],
                "questions": self.s["questions"],
                "digest": self.s["plan_digest"],
            }
        )

    async def discuss_until_approved(self, context):
        self.set_plan(context)
        if (
            context.get("plan_approval_mode") == "auto_when_clear"
            and not self.s["questions"]
            and workflow.patched("auto-approve-clear-plans-v1")
        ):
            self.s["approved_plan"] = self.s["plan_digest"]
            self.s["plan_approval"] = {
                "digest": self.s["plan_digest"],
                "actor": "policy:auto_when_clear",
                "mode": "auto_when_clear",
                "timestamp": workflow.now().isoformat(),
                "revision": self.s["revision"],
            }
            await self.step(
                "queued",
                "Plan auto-approved by policy (0 blocking questions). Sandbox verification, reviews, and manual merge remain required.",
            )
            return
        # A discussion never extends the original approval deadline.
        deadline = workflow.now() + timedelta(days=1)
        while not self.s["approved_plan"]:
            await self.step(
                "awaiting_plan_approval",
                "Answer blocking questions before approval."
                if self.s["questions"]
                else "Discuss or approve this plan. Implementation stays paused until you approve the latest version.",
            )
            try:
                await workflow.wait_condition(
                    lambda: self.s["approved_plan"] or self.pending_discussion or self.cancel_requested,
                    timeout=max(timedelta(0), deadline - workflow.now()),
                )
            except TimeoutError:
                await self.step("expired", "Plan approval expired; create a fresh run.")
                raise StopRun from None
            if self.cancel_requested:
                raise InterruptedError
            if self.s["approved_plan"]:
                break
            message = self.pending_discussion
            self.pending_discussion = None
            # Charge before dispatch; a timeout is ambiguous and must not allow a free retry.
            self.s["discussion_spent"] += 1
            await self.persist()
            result = await self.operation("live_discuss_plan", {"context": context, "message": message})
            if result.get("error"):
                await self.step("needs_attention", result["error"])
                raise StopRun
            context["plan"] = result["plan"]
            self.s["generation"] += 1
            self.s["discussion"].append(
                {
                    "role": "planner",
                    "message": result["answer"],
                    "change_summary": result["change_summary"],
                    "version": self.s["generation"],
                    "timestamp": workflow.now().isoformat(),
                }
            )
            context["discussion"] = list(self.s["discussion"])
            self.set_plan(context)

    async def checked_candidate(self, context, files, protected_tests, *, pending_tests=False):
        stop_stalled = workflow.patched("stop-stalled-repair-v1")
        previous_failures, previous_files = [], {}
        while True:
            checked = await self.operation("live_preflight", {"context": context, "files": files})
            files = checked["files"]
            failures = checked["issues"]
            if not failures:
                args = {"context": context, "files": files, "candidate": "unsealed-preflight"}
                focus = previous_failures[0].get("kind") if len(previous_failures) == 1 else None
                if stop_stalled and focus in REPAIR_TEST_CHECKS:
                    result = await self.operation("live_tests", {**args, "repair_focus": focus})
                    if result.get("focused") and not stalled_repair(
                        previous_failures,
                        [e for e in result["evidence"] if e["status"] != "passed"],
                        previous_files,
                        files,
                    ):
                        result = await self.operation("live_tests", args)
                else:
                    result = await self.operation("live_tests", args)
                failures = [e for e in result["evidence"] if e["status"] != "passed"]
            self.s["verification_failures"] = failures
            if not failures:
                return files
            if any(f.get("code") == "STATE-FIXTURE" and f.get("path") in protected_tests for f in failures):
                await self.step(
                    "needs_attention",
                    "Independent test fixture can corrupt application state. Its setup is protected. "
                    "Review the fixture before retrying. No repair call was charged.",
                )
                raise StopRun
            if stop_stalled and stalled_repair(previous_failures, failures, previous_files, files):
                await self.step(
                    "needs_attention",
                    "Repair stopped early: the same checks failed on unchanged inputs. Review the recorded failures before retrying.",
                )
                raise StopRun
            max_cycles = 3 if workflow.patched("repair-budget-v2") else 2
            max_cycles = min(
                max_cycles + self.s.get("review_repairs", 0), self.s.get("repair_limit", max_cycles)
            )
            if self.s["cycle"] >= max_cycles:
                await self.step(
                    "needs_attention",
                    f"Verification still fails after {max_cycles} repair attempts; no PR published.",
                )
                raise StopRun
            # Never buy a repair that leaves no room for the remaining mandatory calls.
            if self.reserve_verification and not self.has_capacity(1 + int(pending_tests) + 2):
                self.s["stop_code"] = "verification_budget"
                await self.step(
                    "needs_attention",
                    "Repair skipped. The call limit cannot cover another repair and all required verification.",
                )
                raise StopRun
            if self.reserve_verification:
                # Report the effective limit, accounting for prior calls and mandatory checks.
                max_cycles = min(
                    max_cycles,
                    self.s["cycle"]
                    + self.s["budget"]
                    - self.s["spent"]
                    - self.s["reserved"]
                    - int(pending_tests)
                    - 2,
                )
            test_failures = acceptance_repair_failures(failures, protected_tests)
            repair_activity = "live_test_repair" if test_failures else "live_repair"
            repair_agent = "independent test author" if test_failures else "development agent"
            self.s["cycle"] += 1
            await self.step(
                "repairing",
                f"Repair {self.s['cycle']}/{max_cycles}: routing verification failures to the {repair_agent}.",
            )
            repaired = await self.operation(
                repair_activity,
                {
                    "context": context,
                    "files": files,
                    "failures": test_failures or failures,
                    "protected_tests": protected_tests,
                },
                model_calls=1,
            )
            if repaired.get("error"):
                await self.step("needs_attention", repaired["error"])
                raise StopRun
            previous_failures, previous_files = failures, files
            files = repaired["files"]
            await self.step(
                "verifying", "Rechecking repaired code, unit tests, and unchanged regression tests."
            )

    def has_capacity(self, calls: int) -> bool:
        return self.s["spent"] + self.s["reserved"] + calls <= self.s["budget"]

    async def run_reviews(self, args: dict) -> tuple[dict | None, dict | None]:
        if self.reserve_verification and not self.has_capacity(2):
            self.s["stop_code"] = "verification_budget"
            await self.step(
                "needs_attention", "Both independent reviews are required. Insufficient calls remaining."
            )
            raise StopRun
        reviews = await asyncio.gather(
            *[
                self.operation("live_review", {**args, "kind": kind}, model_calls=1)
                for kind in ("code_review", "security_review")
            ],
            return_exceptions=True,
        )
        retain = workflow.patched("retain-completed-review-evidence-v1")
        review_evidence = [r["evidence"] for r in reviews if not isinstance(r, BaseException)]
        if retain:
            self.s["evidence"].extend(review_evidence)
        for result in reviews:
            if isinstance(result, BaseException):
                raise result
        if not retain:
            self.s["evidence"].extend(review_evidence)
        by_kind = {ev.get("kind"): ev for ev in review_evidence}
        if workflow.patched("confirm-review-retry-v1"):
            await self.retry_inconclusive(args, by_kind)
        return by_kind.get("code_review"), by_kind.get("security_review")

    async def retry_inconclusive(self, args, by_kind):
        roles = ("code_review", "security_review")
        pending = [k for k in roles if by_kind.get(k, {}).get("status") == "inconclusive"]
        if (
            not pending
            or self.retry_authorized
            or not self.has_capacity(len(pending))
            or any(
                by_kind.get(k, {}).get("status") not in ("passed", "inconclusive")
                or by_kind[k].get("findings")
                or by_kind[k].get("candidate") != args["candidate"]
                for k in roles
            )
        ):
            return
        self.s["pending_reviews"] = pending
        await self.step(
            "awaiting_review_retry", "Review inconclusive. Confirm a paid retry within 24 hours or cancel."
        )
        try:
            await workflow.wait_condition(
                lambda: self.retry_authorized or self.cancel_requested, timeout=timedelta(hours=24)
            )
        except TimeoutError:
            await self.step("expired", "Review retry was not authorized in time. No PR published.")
            raise StopRun from None
        if self.cancel_requested:
            raise InterruptedError
        for kind in pending:
            result = await self.operation("live_review", {**args, "kind": kind}, model_calls=1)
            original = by_kind[kind]
            self.s.setdefault("prior_reviews", []).append(original)
            self.s["evidence"].remove(original)
            by_kind[kind] = result["evidence"]
            self.s["evidence"].append(result["evidence"])

    @workflow.run
    async def run(self, request: dict) -> dict:
        self.compact_inputs = workflow.patched("compact-candidate-input-v1")
        review_repair_enabled = workflow.patched("code-review-repair-v1")
        extended_budget = workflow.patched("repair-budget-v2")
        self.reserve_verification = workflow.patched("reserve-verification-v1")
        self.s = new_state(
            workflow.info().workflow_id,
            {
                **request,
                "scenario": "live",
                "budget": 10 if extended_budget else (9 if review_repair_enabled else 7),
            },
        )
        ext_ticket = request.get("_external_ticket") or {}
        self.s.update(
            mode="live",
            request_digest=request.get("_request_digest", digest(request)),
            model_usage=[],
            pr=None,
            repository=(
                request.get("_repository_profile", {}).get("repository")
                or ext_ticket.get("repository")
                or "example/task-tracker-pilot"
            ),
            base=None,
            branch="codex/" + workflow.info().workflow_id,
        )
        if workflow.patched("operation-audit-v1"):
            self.s["operations"] = []
        if ext_ticket:
            self.s["ticket"] = ext_ticket
        if ext_ticket.get("backlog_item_id"):
            self.s["backlog_item_id"] = ext_ticket["backlog_item_id"]
            self.s["approved_revision"] = ext_ticket.get("approved_revision")
        if request.get("_retry_of"):
            self.s["recovery_of"] = request["_retry_of"]
        discussion_enabled = workflow.patched("plan-discussion-v1")
        if discussion_enabled:
            self.s.update(
                discussion_enabled=True,
                discussion=[],
                discussion_spent=0,
                discussion_budget=3,
                plan_versions=[],
            )
        try:
            await self.step(
                "planning", "Reading the approved repository and running baseline checks before planning."
            )
            prepared = await self.operation("live_prepare", request, model_calls=1)
            context = prepared["context"]
            self.s.update(
                requirement=context["requirement"],
                base=context["base"]["sha"],
                ticket=context.get("external_ticket") or context["issue"],
                baseline=context["baseline"],
                policy=context["profile"]["id"],
                repository_profile=context["profile"],
                repository=context["profile"].get("repository", self.s["repository"]),
                model_config=context["model_config"],
            )
            if context.get("recovery"):
                self.s["recovery_of"] = context["recovery"]["parent_id"]
                self.s["branch"] = context["recovery"]["branch"]
            if context.get("external_ticket", {}).get("backlog_item_id"):
                self.s["backlog_item_id"] = context["external_ticket"]["backlog_item_id"]
                self.s["approved_revision"] = context["external_ticket"]["approved_revision"]
            if "merge_policy" in context:
                self.s["merge_policy"] = context["merge_policy"]
            if "task_contract" in context:
                self.s["task_contract"] = context["task_contract"]
            if "plan_approval_mode" in context:
                self.s["plan_approval_mode"] = context["plan_approval_mode"]
            if prepared.get("error"):
                await self.step("needs_attention", prepared["error"])
                raise StopRun
            if workflow.patched("project-repair-limit-v1"):
                self.s["repair_limit"] = context["profile"].get("max_repairs", 3)
            correction_enabled = workflow.patched("implementation-schema-correction-v1")
            if correction_enabled:
                self.s["budget"] = min(
                    self.s["budget"],
                    context["profile"].get("max_calls", self.s["budget"]),
                    context["profile"].get("execution_call_limit", self.s["budget"]),
                )
            if spending := context.get("spending"):
                self.s["spending"] = spending
                self.s["budget"] = min(self.s["budget"], spending["execution_calls"])
                self.s["discussion_budget"] = spending["discussion_calls"]
            if self.reserve_verification and not self.has_capacity(4):
                self.s["stop_code"] = "verification_budget"
                await self.step(
                    "needs_attention",
                    "Insufficient calls for implementation, independent tests and both reviews.",
                )
                raise StopRun
            if discussion_enabled:
                await self.discuss_until_approved(context)
            else:
                plan = context["plan"]
                self.s["plan"] = [
                    "Budget: five standard model calls plus at most two repair calls; seven total. Original and independent tests remain protected.",
                    *([f"Change type: {plan['change_kind']}"] if plan.get("change_kind") else []),
                    *plan["steps"],
                    *["Decision: " + x for x in plan.get("decisions", [])],
                    *["Risk: " + x for x in plan["risks"]],
                    *[f"AC-{i + 1}: {x}" for i, x in enumerate(plan["acceptance_tests"])],
                ]
                if plan["questions"]:
                    self.s["questions"] = plan["questions"]
                    await self.step(
                        "needs_attention", "Planner needs clarification: " + " | ".join(plan["questions"])
                    )
                    raise StopRun
                self.s["plan_digest"] = approval_digest(context, discussion=False)
                await self.step(
                    "awaiting_plan_approval",
                    "Review the live plan. Approval allows bounded model calls and PR publication; it does not authorize merge.",
                )
                try:
                    await workflow.wait_condition(
                        lambda: self.s["approved_plan"] or self.cancel_requested, timeout=timedelta(days=1)
                    )
                except TimeoutError:
                    await self.step("expired", "Plan approval expired; create a fresh run.")
                    raise StopRun from None
                if self.cancel_requested:
                    raise InterruptedError
            await self.step(
                "implementing", "Development agent is generating application changes and unit tests."
            )
            implemented = await self.operation("live_implement", context, model_calls=1)
            # A completed but malformed response can be regenerated once. Keep capacity
            # for independent tests and both reviews. Never replay an uncertain provider call.
            if (
                implemented.get("schema_feedback")
                and correction_enabled
                and ("operations" not in self.s or not self.s["reserved"])
                and self.s["spent"] + self.s["reserved"] + 4 <= self.s["budget"]
            ):
                self.s.pop("stop_code", None)
                feedback = implemented["schema_feedback"]
                await self.step("implementing", f"Correcting invalid implementation format once: {feedback}.")
                implemented = await self.operation(
                    "live_implement",
                    {
                        **context,
                        "implementation_correction": f"Regenerate the complete response against output_schema. Fix: {feedback}.",
                    },
                    model_calls=1,
                )
            if implemented.get("error"):
                await self.step("needs_attention", implemented["error"])
                raise StopRun
            await self.step(
                "verifying",
                "Checking syntax, lint, unit tests, and regression before the independent test-agent call.",
            )
            implemented["files"] = await self.checked_candidate(
                context, implemented["files"], [], pending_tests=True
            )
            await self.step("testing", "Independent test agent is adding acceptance and boundary tests.")
            tested = await self.operation(
                "live_test_author", {"context": context, "files": implemented["files"]}, model_calls=1
            )
            if tested.get("error"):
                await self.step("needs_attention", tested["error"])
                raise StopRun
            independent_tests = [
                p
                for p in tested["files"]
                if is_test(p, adapter(context["profile"]), context["profile"].get("workspace_root", ""))
                and p not in implemented["files"]
            ]
            await self.step(
                "verifying",
                "Verifying independent tests; only the test author may correct permitted lint defects.",
            )
            tested["files"] = await self.checked_candidate(context, tested["files"], independent_tests)
            args = {
                "context": context,
                "files": tested["files"],
                "run_id": self.s["id"],
                "timestamp": workflow.now().isoformat(),
            }
            sealed = await self.operation("live_seal", args)
            self.s["candidate"] = sealed["candidate"]
            args["candidate"] = sealed["candidate"]
            await self.step(
                "verifying",
                "Running lint, new tests, and the unchanged baseline suite in a credential-free, offline container.",
            )
            if workflow.patched("independent-evidence-v1"):
                args["independent_tests"] = independent_tests
            tests = await self.operation("live_tests", args)
            self.s["evidence"] = tests["evidence"]
            if any(e["status"] != "passed" for e in tests["evidence"]):
                await self.step(
                    "needs_attention",
                    "Candidate tests failed. No PR published; review the recorded evidence.",
                )
                raise StopRun
            await self.step(
                "verifying",
                "Separate code and security agents are reviewing the exact candidate with independent contexts.",
            )
            code_ev, sec_ev = await self.run_reviews(args)
            if not verify_evidence(self.s["evidence"], self.s["candidate"]):
                can_repair_review = (
                    review_repair_enabled
                    and self.s["cycle"] < self.s.get("repair_limit", 4)
                    and isinstance(sec_ev, dict)
                    and sec_ev.get("status") == "passed"
                    and isinstance(code_ev, dict)
                    and code_ev.get("status") == "failed"
                    and bool(code_ev.get("findings"))
                    and self.s["spent"] + self.s["reserved"] + 3 <= self.s["budget"]
                )
                if not can_repair_review:
                    await self.step(
                        "needs_attention",
                        "Independent review blocked publication. Findings require a new, reviewed run.",
                    )
                    raise StopRun
                await self.step(
                    "repairing",
                    "Code review repair 1/1: fixing non-security review findings and rerunning full verification and independent reviews.",
                )
                if "repair_limit" in self.s:
                    self.s["cycle"] += 1
                    self.s["review_repairs"] = 1
                review_failures = [
                    {"kind": "code_review", "status": "failed", "summary": f} for f in code_ev["findings"]
                ]
                repaired = await self.operation(
                    "live_repair",
                    {
                        "context": context,
                        "files": tested["files"],
                        "failures": review_failures,
                        "protected_tests": independent_tests,
                    },
                    model_calls=1,
                )
                if repaired.get("error"):
                    await self.step("needs_attention", repaired["error"])
                    raise StopRun
                repaired_files = await self.checked_candidate(context, repaired["files"], independent_tests)
                if self.s["spent"] + self.s["reserved"] + 2 > self.s["budget"]:
                    await self.step(
                        "needs_attention",
                        "Execution call limit reached after code-review repair; no PR published.",
                    )
                    raise StopRun
                args = {
                    "context": context,
                    "files": repaired_files,
                    "run_id": self.s["id"],
                    "timestamp": workflow.now().isoformat(),
                }
                sealed = await self.operation("live_seal", args)
                self.s["candidate"] = sealed["candidate"]
                args["candidate"] = sealed["candidate"]
                await self.step(
                    "verifying",
                    "Re-running lint, new tests, and baseline suite after code-review repair.",
                )
                if workflow.patched("independent-evidence-v1"):
                    args["independent_tests"] = independent_tests
                tests = await self.operation("live_tests", args)
                self.s["evidence"] = tests["evidence"]
                if any(e["status"] != "passed" for e in tests["evidence"]):
                    await self.step(
                        "needs_attention",
                        "Candidate tests failed after code-review repair. No PR published.",
                    )
                    raise StopRun
                await self.step(
                    "verifying",
                    "Running fresh code and security reviews on the repaired candidate.",
                )
                await self.run_reviews(args)
                if not verify_evidence(self.s["evidence"], self.s["candidate"]):
                    await self.step(
                        "needs_attention",
                        "Independent review blocked publication. Findings require a new, reviewed run.",
                    )
                    raise StopRun
            if self.cancel_requested:
                raise InterruptedError
            await self.step(
                "publishing",
                "Rechecking ticket and base freshness, then publishing the verified candidate. Merge remains manual.",
            )
            self.s["pr"] = await self.operation(
                "live_publish",
                {
                    **args,
                    "title": self.s["title"],
                    "plan_digest": self.s["approved_plan"],
                    "evidence": self.s["evidence"],
                },
                attempts=2,
            )
            self.s["publication_guard"] = {
                "strategy": "expected-head-lease"
                if context.get("recovery")
                else "create-or-confirm-owned-branch",
                "expected_previous_head": context.get("recovery", {}).get("head"),
                "published_candidate": self.s["candidate"],
                "status": "publisher_confirmed",
                "timestamp": workflow.now().isoformat(),
            }
            if (
                workflow.patched("guarded-auto-merge-v1")
                and context.get("merge_policy", {}).get("mode") == "automatic"
            ):
                await self.finish_merge(context, args)
            else:
                await self.step(
                    "pr_opened",
                    "Real GitHub PR opened. Manual merge required after GitHub checks and human review.",
                )
        except StopRun:
            pass
        except InterruptedError:
            await self.step(
                "cancelled",
                "Automatic work stopped. Inspect any published PR for its current GitHub status.",
            )
        except ActivityError as exc:
            reason = str(exc.cause) if exc.cause else "Integration failed"
            await self.step(
                "merge_unconfirmed" if self.s["state"] == "merging" else "needs_attention",
                reason + ". Check GitHub for any completed publication or merge before retrying.",
            )
        except ValueError:
            await self.step(
                "needs_attention", "Execution budget or contract failed; no further work scheduled."
            )
        await workflow.wait_condition(workflow.all_handlers_finished)
        await self.persist()
        return public_state(self.s)

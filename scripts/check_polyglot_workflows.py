"""Real API + PostgreSQL + Temporal + Docker; deterministic model/GitHub adapters only."""

import asyncio
import hashlib
import json
import os
import subprocess
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from unittest.mock import patch
from uuid import uuid4

import httpx
from sdlc_platform import api
from sdlc_platform.activities import persist
from sdlc_platform.domain import digest
from sdlc_platform.live import activities
from sdlc_platform.live.policy import profile
from sdlc_platform.live.workflow import LiveWorkflow
from sdlc_platform.prs import service as prs
from sdlc_platform.repositories import doctor
from sdlc_platform.storage import migrate
from sdlc_platform.tickets import broker, engine
from sdlc_platform.tickets.workflow import TicketOperationWorkflow
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Worker

BASE = "a" * 40
CONFIG = {"roles": {}, "prompt_version": "offline-polyglot-fixture"}
PUBLISHED = {}
MERGED = set()
CALLS = []


def files(node):
    if node:
        return {
            "package.json": '{"name":"node-fixture","type":"module"}',
            "tsconfig.json": '{"compilerOptions":{"strict":true,"noEmit":true,"target":"ES2022","module":"NodeNext","moduleResolution":"NodeNext"},"include":["src/calc.ts"]}',
            "src/calc.ts": "export function identity(value: number): number { return value; }\n",
            "src/calc.test.ts": "import {test} from 'node:test';\nimport assert from 'node:assert/strict';\nimport {identity} from './calc.ts';\ntest('preserves identity',()=>assert.equal(identity(2),2));\n",
        }
    return {
        "pyproject.toml": "[tool.ruff]\nline-length = 110\n",
        "src/calc.py": "def identity(value):\n    return value\n",
        "tests/test_baseline.py": "from calc import identity\n\n\ndef test_identity():\n    assert identity(2) == 2\n",
    }


class GitHub:
    def __init__(self):
        self.repo = profile()["repository"]

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def base(self):
        return {"sha": BASE, "tree": "b" * 40}

    def files(self, tree):
        return files(self.repo.endswith("/node"))

    def fresh(self, context, **kwargs):
        assert context["base"]["sha"] == BASE

    def call(self, method, path):
        assert method == "GET", "Read-only Doctor/reconciliation only"
        if not path:
            return {"default_branch": "main"}
        if path.startswith("git/ref/"):
            return {"object": {"sha": BASE}}
        if path.startswith("git/commits/"):
            return {"tree": {"sha": "b" * 40}}
        if path == "pulls/1":
            return {
                "state": "closed" if self.repo in MERGED else "open",
                "merged": self.repo in MERGED,
                "mergeable": True,
                "head": {"sha": PUBLISHED[self.repo]["candidate"], "repo": {"full_name": self.repo}},
                "base": {"ref": "main"},
                "merge_commit_sha": "f" * 40,
                "merged_at": "2026-12-03T12:00:00Z",
            }
        return []

    def commit(self, base, changes, run_id, timestamp):
        return hashlib.sha1(json.dumps(changes, sort_keys=True).encode()).hexdigest()

    def publish(self, context, candidate, run_id, title, body):
        assert context["profile"]["stack_adapter"] in ("python-pytest-ruff", "node-typescript")
        PUBLISHED[self.repo] = {
            "number": 1,
            "url": f"https://github.com/{self.repo}/pull/1",
            "candidate": candidate,
        }
        return PUBLISHED[self.repo]


class Model:
    def complete(self, role, prompt, payload):
        p = payload["repository_policy"]
        node = p["stack_adapter"] == "node-typescript"
        CALLS.append((p["repository"], role))
        assert ("Node/TypeScript" if node else "Python") in payload["stack_guidance"]
        criteria = payload.get("criteria") or ["Add returns the sum of two numbers"]
        if role == "planner":
            value = {
                "steps": ["Add a pure addition function and tests"],
                "risks": [],
                "questions": [],
                "decisions": ["Preserve identity behavior"],
                "acceptance_tests": [{"criterion_id": "AC-1", "tests": ["Positive and negative addition"]}],
            }
        elif role == "implementer":
            repair = "failures" in payload
            if node:
                source = files(True)["src/calc.ts"] + (
                    "export function add(a: number,b: number): number { return a + b; }\n"
                    if repair
                    else "export function add(a: number,b: number): number { return a - b; }\n"
                )
                changed = [{"path": "src/calc.ts", "content": source}]
                if not repair:
                    changed.append(
                        {
                            "path": "tests/add.test.ts",
                            "content": "import {test} from 'node:test';\nimport assert from 'node:assert/strict';\nimport {add} from '../src/calc.ts';\ntest('adds positive numbers',()=>assert.equal(add(2,3),5));\n",
                        }
                    )
            else:
                changed = [
                    {
                        "path": "src/calc.py",
                        "content": files(False)["src/calc.py"] + "\n\ndef add(a, b):\n    return a + b\n",
                    },
                    {
                        "path": "tests/test_add.py",
                        "content": "from calc import add\n\n\ndef test_add():\n    assert add(2, 3) == 5\n",
                    },
                ]
            value = {"summary": "Implement approved addition", "files": changed}
            if repair:
                value.update(
                    diagnosis="The implementation subtracted instead of adding; preserve baseline identity and fix the arithmetic.",
                    addressed_findings=[f["finding_id"] for f in payload["failures"]],
                )
        elif role == "test_author":
            value = {
                "summary": "Independent negative-number acceptance check",
                "files": [
                    {
                        "path": "tests/acceptance.test.ts" if node else "tests/test_acceptance_add.py",
                        "content": "import {test} from 'node:test';\nimport assert from 'node:assert/strict';\nimport {add} from '../src/calc.ts';\ntest('adds negative numbers',()=>assert.equal(add(-2,1),-1));\n"
                        if node
                        else "from calc import add\n\n\ndef test_negative_addition():\n    assert add(-2, 1) == -1\n",
                    }
                ],
            }
        else:
            value = {
                "status": "passed",
                "summary": "Deterministic independent review fixture",
                "findings": [],
                "advisories": [],
                "criteria": ["Addition verified" for _ in criteria],
            }
        return value, {
            "role": role,
            "provider": "offline-fixture",
            "model": "deterministic",
            "usage": {"total_tokens": 0},
        }


async def wait(handle, state):
    for _ in range(600):
        s = await handle.query("snapshot")
        if s["state"] == state:
            return s
        if s["state"] in {"needs_attention", "expired", "cancelled"}:
            raise AssertionError(s["events"][-3:])
        await asyncio.sleep(0.25)
    raise AssertionError("Workflow did not reach " + state)


async def main():
    os.environ.update(
        DATABASE_URL=os.environ["TICKET_TEST_DATABASE_URL"],
        SDLC_REPOSITORY_REGISTRY="1",
        SDLC_PAID_EMBEDDINGS="0",
        SDLC_COOKIE_SECURE="false",
    )
    for variable, tag in [
        ("LIVE_SANDBOX_IMAGE", "sdlc-python-runtime:local"),
        ("LIVE_NODE_SANDBOX_IMAGE", "sdlc-node-runtime:local"),
    ]:
        os.environ[variable] = (
            await asyncio.to_thread(
                subprocess.check_output, ["docker", "image", "inspect", tag, "--format", "{{.Id}}"], text=True
            )
        ).strip()
    migrate()
    with ExitStack() as patches:
        for module in [activities, doctor, prs]:
            patches.enter_context(patch.object(module, "GitHub", GitHub))
        patches.enter_context(patch.object(activities, "Model", Model))
        for name in ["validate_run_configuration", "validate_model_access"]:
            patches.enter_context(patch.object(activities, name, lambda *a: None))
        patches.enter_context(
            patch.object(
                engine,
                "runner_health",
                lambda: {"ready": True, "model_catalog": {"defaults": {}}, "model_config": CONFIG},
            )
        )
        patches.enter_context(patch.object(engine, "get_model_profile", lambda: {"selection": {}}))
        patches.enter_context(patch.object(engine, "resolve_selection", lambda *a: CONFIG))
        async with await WorkflowEnvironment.start_local(ui=False) as env:
            api.app.state.temporal = env.client
            selected = [
                getattr(activities, name)
                for name in [
                    "live_prepare",
                    "live_discuss_plan",
                    "live_implement",
                    "live_preflight",
                    "live_tests",
                    "live_repair",
                    "live_test_author",
                    "live_test_repair",
                    "live_seal",
                    "live_review",
                    "live_publish",
                ]
            ]
            with ThreadPoolExecutor(max_workers=4) as executor:
                async with Worker(
                    env.client,
                    task_queue="sdlc-live",
                    workflows=[LiveWorkflow, TicketOperationWorkflow],
                    activities=[persist, broker.ticket_operation, *selected],
                    activity_executor=executor,
                ):
                    for node, mode in [(False, "local"), (True, "token")]:
                        os.environ["SDLC_AUTH_MODE"] = mode
                        os.environ["SDLC_OPERATOR_TOKEN"] = "offline-fixture-operator-token-not-a-real-secret"
                        os.environ["SDLC_OPERATOR_LABEL"] = "Fixture Operator"
                        repo = "polyglot-" + uuid4().hex[:8] + ("/node" if node else "/python")
                        headers = {
                            "origin": "http://127.0.0.1:4180",
                            "x-sdlc-client": "local-demo",
                            "x-sdlc-repository": repo,
                        }
                        async with httpx.AsyncClient(
                            transport=httpx.ASGITransport(app=api.app),
                            base_url="http://127.0.0.1:4180",
                            headers=headers,
                            timeout=300,
                        ) as client:

                            async def post(path, value):
                                response = await client.post(path, json=value)
                                assert response.status_code in (200, 201, 202), (path, response.text)
                                return response.json()

                            if mode == "token":
                                assert (await client.get("/v1/runs")).status_code == 401
                                login = await post(
                                    "/v1/auth/session", {"token": os.environ["SDLC_OPERATOR_TOKEN"]}
                                )
                                client.headers["x-sdlc-csrf"] = login["csrf"]
                            item = await post(
                                "/v1/repositories",
                                {
                                    "slug": repo,
                                    "display_name": "Polyglot fixture",
                                    "stack_adapter": "node-typescript" if node else "python-pytest-ruff",
                                    "allowed_paths": ["src/**", "tests/**", "README.md"],
                                },
                            )
                            checked = await post(
                                "/v1/repositories/preflight",
                                {"slug": repo, "expected_revision": item["revision"], "baseline": True},
                            )
                            assert checked["status"] == "ready", checked
                            print("PASS real Repo Doctor and offline baseline:", mode, repo, flush=True)
                            ticket = await post(
                                "/v1/backlog",
                                {
                                    "title": "Add arithmetic support",
                                    "requirement": "Add a pure addition function while preserving identity.",
                                    "acceptance_criteria": ["Add returns the sum of two numbers"],
                                },
                            )
                            for action in ["ready", "approve"]:
                                await post(
                                    "/v1/backlog/" + ticket["id"] + "/commands",
                                    {"expected_revision": 1, "action": action},
                                )
                            run = await post(
                                "/v1/backlog/" + ticket["id"] + "/handoff", {"approved_revision": 1}
                            )
                            duplicate = await post(
                                "/v1/backlog/" + ticket["id"] + "/handoff", {"approved_revision": 1}
                            )
                            assert run["id"] == duplicate["id"]
                            await engine.dispatch_one(env.client)
                            handle = env.client.get_workflow_handle(run["id"])
                            snapshot = await wait(handle, "awaiting_plan_approval")
                            assert len([c for c in CALLS if c[0] == repo]) == 1
                            await post(
                                "/v1/runs/" + run["id"] + "/commands",
                                {
                                    "command_id": str(uuid4()),
                                    "expected_revision": snapshot["revision"],
                                    "action": "approve_plan",
                                    "plan_digest": snapshot["plan_digest"],
                                },
                            )
                            result = await asyncio.wait_for(handle.result(), 240)
                            assert result["state"] == "pr_opened", result["events"][-3:]
                            assert result["cycle"] == (1 if node else 0)
                            assert len(result["evidence"]) == 5 and all(
                                e["status"] == "passed" for e in result["evidence"]
                            )
                            assert result["plan_approval"]["actor"]["label"] == (
                                "Fixture Operator" if node else "local-owner"
                            )
                            MERGED.add(repo)
                            observed = await asyncio.to_thread(prs.refresh, run["id"])
                            assert observed["state"] == "pr_merged"
                            exported = (await client.get("/v1/runs/" + run["id"] + "/audit-bundle")).json()
                            assert digest(exported["bundle"]) == exported["integrity"]["digest"]
                            assert exported["bundle"]["requirement"]["backlog_item_id"] == ticket["id"]
                            assert (
                                exported["bundle"]["context_snapshots"]
                                and exported["bundle"]["publication"]["pr_lifecycle"]["merge_commit_sha"]
                                == "f" * 40
                            )
                            assert exported["bundle"]["accounting"]["recorded_total_tokens"] == 0
                            assert (
                                "## Human plan approval"
                                in (await client.get("/v1/runs/" + run["id"] + "/audit-bundle.md")).text
                            )
                            print(
                                "PASS full "
                                + mode
                                + " "
                                + ("Node repair" if node else "Python")
                                + " journey: backlog, intake, human plan gate, real sandbox, independent reviews, reconciled PR and audit digest",
                                flush=True,
                            )
                            if node:
                                assert (await client.delete("/v1/auth/session")).status_code == 200
                                assert (
                                    await client.get("/v1/runs/" + run["id"] + "/audit-bundle")
                                ).status_code == 401
    print("PASS shared-operator token logout revokes evidence access; zero paid model calls", flush=True)


if __name__ == "__main__":
    asyncio.run(main())

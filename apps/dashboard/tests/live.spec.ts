import {modelCatalog} from "./model-fixtures";
import { test, expect } from "./fixtures";

test("unconfigured live runner cannot start a run", async ({ page }) => {
  await page.route("**/v1/**", route => {
    const path = new URL(route.request().url()).pathname;
    return route.fulfill({ json: path.endsWith("/status") ? {ready: false, reason: "Configure provider credentials locally"} : path.endsWith("/health") ? {status: "ok"} : [] });
  });
  await page.goto("/");
  await page.getByRole("button", {name: "+ Live pilot run"}).click();
  await expect(page.getByRole("heading", {name: "Start a live pilot requirement"})).toBeVisible();
  await expect(page.getByRole("button", {name: "Create live run", exact: true})).toBeDisabled();
  await expect(page.getByText("Configure provider credentials locally", {exact: false})).toBeVisible();
  expect(await page.locator('input[type="password"]').count()).toBe(0);
});

test("live run uses its own endpoint and never claims CI or merge completion", async ({ page }) => {
  let created = false;
  const run = {id: "live-fixture", mode: "live", title: "Create a task", requirement: "A live fixture requirement",
    criteria: ["A task can be created"], state: "pr_opened", revision: 10, generation: 1, budget: 5,
    spent: 5, reserved: 0, cycle: 0, plan: ["Implement the task API"], plan_digest: "plan", candidate: "a".repeat(40),
    evidence: [{kind: "unit_tests", status: "passed", tests: 12, criteria_results:[{id:"AC-1",status:"passed",cases:[{module:"tests.test_independent",test:"test_ac1_returns_created",status:"passed"}]}], summary: "12 passed", candidate: "a".repeat(40)}, {kind: "security_review", status: "passed", tests: null, summary: "Local pilot accepted", candidate: "a".repeat(40), findings: [], advisories: ["Add public ingress limits before deployment"]}],
    events: [], repository: "example/task-tracker-pilot", base: "base",
    pr: {url: "https://github.com/example/task-tracker-pilot/pull/2", number: 2, candidate: "a".repeat(40)},
    model_config: {roles: {implementer: {provider:"openai", model:"example-model"}}},
    model_usage: [{role: "implementer", provider: "openai", model:"example-model", usage:{total_tokens:200},context_manifest:{bytes:1500,limit:2000,planned:["src/store.py"],included:["src/store.py"],trimmed:["README.md"],near_limit:[]}}]};
  await page.route("**/v1/**", async route => {
    const path = new URL(route.request().url()).pathname;
    if (path === "/v1/model-profile") return route.fulfill({json:{revision:0,selection:null,catalog:modelCatalog}});
    if (path === "/v1/live/runs") {
      const body = route.request().postDataJSON();
      expect(body.scenario).toBeUndefined();
      expect(body.issue_number).toBeNull();
      expect(body.plan_approval_mode).toBe("auto_when_clear");
      expect(body.model_selection).toEqual(modelCatalog.defaults);
      expect(route.request().headers()["idempotency-key"]).toBeTruthy();
      created = true;
      return route.fulfill({json: {id: run.id, mode: "live"}, status: 202});
    }
    return route.fulfill({json: path.endsWith("/status") ? {ready: true, reason: "Configured"} : path.endsWith("/health") ? {status: "ok"} : path === "/v1/runs" ? (created ? [run] : []) : run});
  });
  await page.goto("/");
  await page.getByRole("button", {name: "+ Live pilot run"}).click();
  await page.getByLabel("Plan approval for this run").selectOption("auto_when_clear");
  await page.getByRole("button", {name: "Create live run", exact:true}).click();
  await expect(page.getByRole("region", {name: "Pull request summary"})).toContainText("PR #2");
  await expect(page.getByRole("link", {name: "Open PR on GitHub ↗"})).toHaveAttribute("href", run.pr.url);
  await expect(page.getByText("Local tests and agent reviews passed.", {exact:false})).toContainText("does not claim CI or merge has completed");
  await expect(page.getByRole("button", {name: "Acknowledge simulated review"})).toHaveCount(0);
  await expect(page.getByRole("link", {name: "View diagnostic details"})).toHaveAttribute("href", "/v1/runs/live-fixture/diagnostics");
  await page.getByText(/Source context · 1 file/).first().click();
  await expect(page.getByText(/Required by plan/).first()).toBeVisible();
  await expect(page.getByText(/Optional files removed/).first()).toContainText("README.md");
  await page.getByText("Acceptance criteria · independent tests").click();
  await expect(page.getByText(/test_ac1_returns_created/)).toBeVisible();
  await expect(page.getByText("Advisory notes", {exact:true})).toBeVisible();
  await expect(page.getByText("Add public ingress limits before deployment")).toBeVisible();
  await expect(page.getByText("Blocking findings", {exact:true})).toHaveCount(0);
  await page.setViewportSize({width:390,height:844});
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBeTruthy();
});

test("issue intake shows and confirms the effective repository approval policy", async ({ page }) => {
  await page.route("**/v1/**", async route => {
    const path = new URL(route.request().url()).pathname;
    if (path === "/v1/model-profile") return route.fulfill({json:{revision:0,selection:null,catalog:modelCatalog}});
    if (path === "/v1/live/status") return route.fulfill({json:{ready:true,plan_approval_mode:"auto_when_clear"}});
    if (path === "/v1/health") return route.fulfill({json:{status:"ok"}});
    if (path === "/v1/live/runs") return route.fulfill({status:409,json:{detail:"Repository plan approval changed. Review the current policy before starting."}});
    return route.fulfill({json:[]});
  });
  await page.goto("/");
  await page.getByRole("button",{name:"+ Live pilot run",exact:true}).click();
  const approval=page.getByLabel("Plan approval for this run");
  await expect(page.getByText(/Clear plans with zero blocking questions can be auto-approved./).last()).toBeVisible();
  await approval.selectOption("manual");
  await expect(page.getByText("Human plan approval is required before implementation.",{exact:false})).toBeVisible();
  await page.getByLabel("GitHub issue number (optional)",{exact:true}).fill("12");
  await expect(approval).toHaveCount(0);
  await expect(page.getByText(/Clear plans with zero blocking questions can be auto-approved./).last()).toBeVisible();
  const request=page.waitForRequest(r=>r.url().endsWith("/v1/live/runs")&&r.method()==="POST");
  await page.getByRole("button",{name:"Create live run",exact:true}).click();
  expect((await request).postDataJSON()).toEqual({issue_number:12,expected_plan_approval_mode:"auto_when_clear"});
  await expect(page.getByText("Repository plan approval changed. Review the current policy before starting.",{exact:false})).toBeVisible();
});

test("stopped live run shows the failing test and repair count", async ({ page }) => {
  const run = {id: "live-failure", mode: "live", title: "Concurrency check", requirement: "Bound task capacity",
    criteria: ["Concurrent requests preserve capacity"], state: "needs_attention", revision: 10, generation: 1,
    budget: 7, spent: 4, reserved: 0, cycle: 2, plan: null, plan_digest: null, candidate: null, evidence: [],
    stop_reason: {code: "sandbox_test_failure", label: "Sandbox Test Failure"},
    verification_failures: [{kind: "unit_tests", summary: "FAILED tests/test_tasks.py::test_concurrent_capacity_limit - assert 5 == 1"}],
    events: [{sequence:1, state:"needs_attention", message:"Repair limit reached", timestamp:"2026-12-02T23:38:08Z"}]};
  await page.route("**/v1/**", route => {
    const path = new URL(route.request().url()).pathname;
    return route.fulfill({json: path.endsWith("/status") ? {ready: true} : path.endsWith("/health") ? {status:"ok"} : path === "/v1/runs" ? [run] : run});
  });
  await page.goto("/");
  await expect(page.getByText("Stopped: test_concurrent_capacity_limit failed after 2 repair attempts.", {exact:true})).toBeVisible();
  await expect(page.getByText(/No PR recorded in Studio/)).toBeVisible();
  await expect(page.getByText(/Review the failing tests and the last repair/)).toBeVisible();
  await expect(page.getByText("Repeated failures on unchanged inputs can stop repair early.", {exact:false})).toBeVisible();
  await expect(page.getByText("See the timeline for the last recorded step.", {exact:false})).toHaveCount(0);
});

test("a local block is separate from unknown provider usage", async ({page})=>{
  const run = {id:"live-local", mode:"live", title:"Update delivery", requirement:"Record delivery",
    criteria:["Delivery recorded"],state:"needs_attention",revision:4,generation:1,budget:7,spent:2,
    reserved:0,cycle:1,evidence:[],operations:[{outcome:"blocked_locally",activity:"live_repair"}],
    stop_reason:{code:"local_model_block",label:"Blocked before the agent call"},
    events:[{sequence:1,state:"needs_attention",message:"Required context exceeds the limit",timestamp:"2026-12-13T12:00:00Z"}]};
  await page.route("**/v1/**",route=>{
    const path = new URL(route.request().url()).pathname;
    return route.fulfill({json:path.endsWith("/status")?{ready:true}:path.endsWith("/health")?{status:"ok"}:path==="/v1/runs"?[run]:run});
  });
  await page.goto("/");
  await expect(page.getByText(/Its reservation was released/)).toBeVisible();
  await expect(page.getByText(/remain unconfirmed/)).toHaveCount(0);
  await page.reload();
  await expect(page.getByText(/Its reservation was released/)).toBeVisible();
});

test("inconclusive review and unconfirmed call are not presented as a pass or running work", async ({page}) => {
  const run = {id:"live-inconclusive", mode:"live", title:"Review interrupted", requirement:"Verify independent review",
    criteria:["Behavior verified"], state:"needs_attention", revision:10, generation:1, budget:7, spent:4, reserved:1,
    cycle:0, plan:null, plan_digest:null, candidate:"sha", events:[], discussion_enabled:true, discussion_spent:1, discussion_budget:3,
    evidence:[{kind:"security_review",status:"inconclusive",tests:null,candidate:"sha",summary:"Invalid reviewer evidence"}]};
  await page.route("**/v1/**", route => {
    const path=new URL(route.request().url()).pathname;
    return route.fulfill({json:path.endsWith("/health")?{status:"ok"}:path.endsWith("/status")?{ready:true}:path==="/v1/runs"?[run]:run});
  });
  await page.goto('/');
  await expect(page.getByText(/Retry paused/)).toBeVisible();
  await expect(page.locator('.result.inconclusive')).toHaveText('inconclusive');
  await expect(page.getByText('The run has stopped;', {exact:false})).toBeVisible();
  await expect(page.getByText('Completed or reserved calls: 6.', {exact:false})).toBeVisible();
  await expect(page.getByRole('button',{name:'Approve this plan'})).toHaveCount(0);
});

test("blocked disk prevents live work and keeps simulation available", async ({page}) => {
  await page.route("**/v1/**", route => {
    const path = new URL(route.request().url()).pathname;
    return route.fulfill({json: path.endsWith("/live/status")
      ? {ready:false, host_disk:{free_bytes:1610612736},runtime_disk:{free_bytes:8589934592},disk_status:"blocked", reason:"Less than 2 GiB free disk space."}
      : path === "/v1/runs" ? [] : {status:"ok"}});
  });
  await page.goto("/");
  await expect(page.getByText(/1.5 GiB free · 2 GiB minimum/)).toBeVisible();
  await expect(page.getByRole("button",{name:"Check disk space"})).toBeVisible();
  await expect(page.getByRole("button",{name:"+ Live pilot run",exact:true})).toBeDisabled();
  await expect(page.getByRole("button",{name:"+ Free simulation",exact:true})).toBeEnabled();
  await expect(page.getByText("Live runner ready")).toHaveCount(0);
});

test("a changed base takes precedence over earlier failed tests", async ({page}) => {
  const run = {id:"live-stale",mode:"live",title:"Stale plan",requirement:"Keep current",criteria:["Fresh base"],
    state:"needs_attention",revision:4,generation:1,budget:7,spent:2,reserved:0,cycle:1,evidence:[],
    stop_reason:{code:"base_changed",label:"Base branch changed"},
    verification_failures:[{kind:"unit_tests",summary:"FAILED tests/test_tasks.py::test_old"}],
    events:[{sequence:1,state:"needs_attention",message:"Base changed; create a new run",timestamp:"2026-12-02T23:38:08Z"}]};
  await page.route("**/v1/**", route => {
    const path = new URL(route.request().url()).pathname;
    return route.fulfill({json:path.endsWith("/live/status") ? {ready:true,execution_limit:7}
      : path === "/v1/runs" ? [run] : path.endsWith("/health") ? {status:"ok"} : run});
  });
  await page.goto("/");
  await expect(page.locator(".journey-paused")).toHaveText("Base changed; create a new run");
  await expect(page.getByText(/Start a new run from the latest base/)).toBeVisible();
  await page.getByRole("button",{name:"+ Live pilot run",exact:true}).click();
  await expect(page.getByText(/up to 7 execution calls/)).toBeVisible();
});

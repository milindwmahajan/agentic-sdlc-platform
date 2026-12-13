import { test, expect } from "./fixtures";
const initial = () => ({
  id: "fixture-run",
  title: "Validate retry configuration",
  requirement: "Reject invalid settings before invoking the operation.",
  criteria: [
    "Invalid settings do not execute",
    "Valid settings remain compatible",
  ],
  state: "awaiting_plan_approval",
  revision: 2,
  generation: 1,
  budget: 20,
  spent: 0,
  reserved: 0,
  cycle: 0,
  plan: [
    "Validate configuration",
    "Write boundary tests",
    "Run independent regression checks",
  ],
  plan_digest: "fixture-plan",
  candidate: null as string | null,
  evidence: [] as any[],
  events: [
    {
      sequence: 2,
      state: "awaiting_plan_approval",
      message: "Fixture plan is ready for owner approval.",
      timestamp: "2026-12-02T12:00:00Z",
    },
  ],
});
test("approval, evidence, and review are visibly simulated", async ({
  page,
}) => {
  let run = initial();
  await page.route("**/v1/**", async (route) => {
    const u = new URL(route.request().url());
    if (u.pathname.endsWith("/health"))
      return route.fulfill({ json: { status: "ok", merge_enabled: false } });
    if (u.pathname.endsWith("/commands")) {
      const c = route.request().postDataJSON();
      expect(c.expected_revision).toBe(run.revision);
      if (c.action === "approve_plan") {
        expect(c.plan_digest).toBe(run.plan_digest);
        run = {
          ...run,
          state: "ready_for_review",
          revision: 3,
          spent: 6,
          candidate: "sim-1-0",
          evidence: [
            "code_review",
            "security_review",
            "unit_tests",
            "regression_tests",
          ].map((kind) => ({
            kind,
            status: "passed",
            tests: kind.endsWith("tests") ? 12 : null,
            summary: "SIMULATED: fixture passed; no repository code ran",
            candidate: "sim-1-0",
          })),
        };
      }
      if (c.action === "accept_review")
        run = { ...run, state: "reviewed", revision: 4 };
      return route.fulfill({ json: { status: "applied" } });
    }
    return route.fulfill({ json: u.pathname === "/v1/runs" ? [run] : run });
  });
  await page.goto("/");
  await expect(
    page.getByText("SIMULATION MODE", { exact: true }),
  ).toBeVisible();
  await page.getByRole("checkbox").check();
  await page.getByRole("button", { name: "Approve this plan" }).click();
  await expect(
    page.getByText("Verification evidence", { exact: true }),
  ).toBeVisible();
  await expect(page.getByText("Fixture results, not real tests")).toBeVisible();
  await page.evaluate(() => window.scrollTo(0, 0));
  await page.screenshot({
    path: new URL("../../../.artifacts/dashboard-desktop.png", import.meta.url)
      .pathname,
    fullPage: true,
  });
  await page
    .getByRole("button", { name: "Acknowledge simulated review" })
    .click();
  await expect(page.locator(".badge")).toHaveText("reviewed");
  await expect(
    page.getByRole("button", { name: "Approve this plan" }),
  ).toHaveCount(0);
});
test("mobile form fits viewport and excludes real integrations", async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.route("**/v1/**", (route) =>
    route.fulfill({
      json: route.request().url().endsWith("/health") ? { status: "ok" } : [],
    }),
  );
  await page.goto("/");
  await page.getByRole("button", { name: "+ Free simulation" }).click();
  await expect(page.getByLabel("Business requirement")).toBeVisible();
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBeTruthy();
  await page.evaluate(() => window.scrollTo(0, 0));
  await page.screenshot({
    path: new URL("../../../.artifacts/dashboard-mobile.png", import.meta.url)
      .pathname,
    fullPage: true,
  });
});
test("backend outage disables actions and marks stale state", async ({
  page,
}) => {
  await page.route("**/v1/**", (route) =>
    route.fulfill({ status: 503, json: { detail: "Unavailable" } }),
  );
  await page.goto("/");
  await page.getByRole("button", { name: "+ Free simulation" }).click();
  await expect(
    page.getByRole("button", { name: "Create simulation", exact: true }),
  ).toBeDisabled();
  await expect(
    page.getByText("Service connection unavailable.", { exact: false }),
  ).toBeVisible();
});

test("search and attention filters preserve the selected workflow", async ({ page }) => {
  const pending = initial();
  const closed = { ...initial(), id: "closed-run", title: "Completed fixture", state: "reviewed" };
  await page.route("**/v1/**", (route) => {
    const path = new URL(route.request().url()).pathname;
    return route.fulfill({ json: path.endsWith("/health") ? { status: "ok" } : path === "/v1/runs" ? [pending, closed] : pending });
  });
  await page.goto("/");
  await expect(page.locator(".run-item")).toHaveCount(2);
  await expect(page.locator('.stages [aria-current="step"]')).toContainText("Plan approval");
  await page.getByRole("button", { name: "Needs attention", exact: true }).click();
  await expect(page.locator(".run-item")).toHaveCount(1);
  await page.getByRole("searchbox", { name: "Search runs" }).fill("no matching requirement");
  await expect(page.getByRole("heading", { name: "No matching runs" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Approve this plan" })).toBeVisible();
  await page.getByRole("button", { name: "Clear filters" }).click();
  await expect(page.locator(".run-item")).toHaveCount(2);
  await page.getByRole("button", { name: "Closed", exact: true }).click();
  await expect(page.locator(".run-item")).toHaveCount(1);
  await expect(page.locator(".run-item")).toContainText("Completed fixture");
});

test('initial connection is pending, not an outage; real failures still recover', async ({page}) => {
  let release!: () => void;
  const pending = new Promise<void>(resolve => { release = resolve; });
  let fail = false;
  await page.route('**/v1/**', async route => {
    const path = new URL(route.request().url()).pathname;
    if (path === '/v1/health') {
      await pending;
      return route.fulfill({status: fail ? 503 : 200, json: {status: fail ? 'unavailable' : 'ok'}});
    }
    return route.fulfill({json: path === '/v1/live/status' ? {ready: true} : []});
  });
  await page.goto('/');
  await expect(page.locator('.connection')).toHaveText('Connecting to services…');
  await expect(page.getByText('Service connection unavailable.', {exact:false})).toHaveCount(0);
  await page.getByRole('button', {name:'+ Free simulation',exact:true}).click();
  await expect(page.getByRole('button', {name:'Create simulation',exact:true})).toBeDisabled();
  await page.getByRole('button', {name:'Delivery Board',exact:true}).click();
  await expect(page.locator('.board-status')).toHaveText('Connecting to services…');
  release();
  await expect(page.locator('.connection')).toHaveText('Live runner ready');
  fail = true;
  await expect(page.getByText('Service connection unavailable.', {exact:false})).toBeVisible();
  fail = false;
  await expect(page.getByText('Service connection unavailable.', {exact:false})).toHaveCount(0);
});

test('live run displays validated LangSmith trace link and rejects unsafe URLs', async ({page}) => {
  const safeUrl = 'https://smith.langchain.com/o/org/projects/p/proj/r/run-1';
  const safeRun = {
    ...initial(),
    id: 'live-traced-1',
    mode: 'live',
    state: 'pr_opened',
    trace: {
      provider: 'langsmith',
      trace_id: 'tid-1',
      project: 'agentic-sdlc-platform',
      trace_url: safeUrl,
      trace_mode: 'scrubbed',
    },
  };
  const unsafeRun = {
    ...initial(),
    id: 'live-unsafe-1',
    title: 'Unsafe URL run',
    mode: 'live',
    state: 'pr_opened',
    trace: {
      provider: 'langsmith',
      trace_id: 'tid-2',
      project: 'agentic-sdlc-platform',
      trace_url: 'javascript:alert(1)',
      trace_mode: 'scrubbed',
    },
  };
  await page.route('**/v1/**', async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith('/health')) return route.fulfill({json: {status: 'ok', mode: 'hybrid'}});
    if (path === '/v1/runs') return route.fulfill({json: [safeRun, unsafeRun]});
    if (path.endsWith('/live-unsafe-1')) return route.fulfill({json: unsafeRun});
    return route.fulfill({json: safeRun});
  });
  await page.goto('/');
  const link = page.getByRole('link', {name: 'View Trace in LangSmith ↗'});
  await expect(link).toBeVisible();
  await expect(link).toHaveAttribute('href', safeUrl);
  await expect(link).toHaveAttribute('rel', 'noopener noreferrer');

  await page.getByRole('button', {name: /Unsafe URL run/}).click();
  await expect(page.getByRole('heading', {name: 'Unsafe URL run'})).toBeVisible();
  await expect(page.getByRole('link', {name: 'View Trace in LangSmith ↗'})).toHaveCount(0);
});

test('single run 404 keeps service connection online and falls back to list snapshot', async ({page}) => {
  const run = {...initial(), id: 'archived-run-1', title: 'Archived completed run', state: 'reviewed'};
  await page.route('**/v1/**', async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith('/health')) return route.fulfill({json: {status: 'ok'}});
    if (path === '/v1/runs') return route.fulfill({json: [run]});
    if (path === '/v1/runs/archived-run-1') return route.fulfill({status: 404, json: {detail: 'Run not found'}});
    return route.fulfill({json: {ready: false}});
  });
  await page.goto('/');
  await expect(page.getByRole('heading', {name: 'Archived completed run'})).toBeVisible();
  await expect(page.getByText('Service connection unavailable.', {exact: false})).toHaveCount(0);
  await page.getByRole('button', {name: '+ Free simulation'}).click();
  await expect(page.getByRole('button', {name: 'Create simulation', exact: true})).toBeEnabled();
});

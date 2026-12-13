import { test, expect } from './fixtures';

test('getting started guide launches simulation, dismisses persistently, and reopens', async ({ page }) => {
  const existing = Array.from({length:100}, (_, i) => ({
    id: `fixture-${i}`, title: `Previous run ${i}`, requirement: 'A saved test run',
    mode: 'simulation', state: 'reviewed', revision: 1, generation: 1,
    criteria: ['The saved test passes'], budget: 20, spent: 6, reserved: 0, cycle: 0,
    plan: [], candidate: null, evidence: [], events: [],
  }));
  await page.route('**/v1/**', async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path === '/v1/health') return route.fulfill({ json: { status: 'ok' } });
    if (path === '/v1/live/status') return route.fulfill({json:{ready:true, plan_approval_mode:'auto_when_clear'}});
    if (path === '/v1/runs') return route.fulfill({json:existing});
    if (path.startsWith('/v1/runs/')) return route.fulfill({json:existing[0]});
    return route.fulfill({ json: [] });
  });
  await page.goto('/');
  const guide = page.getByRole('region', { name: 'Getting started guide' });
  await expect(guide).toBeVisible();
  await expect(guide).toContainText('Clear plans with zero blocking questions can be auto-approved.');
  await expect(guide.getByRole('button', {name:'Create an epic', exact:true})).toBeVisible();
  await expect(page.getByRole('button', {name:'+ Free simulation', exact:true})).toHaveClass(/primary/);
  await expect(page.getByRole('button', {name:'+ Live pilot run', exact:true})).not.toHaveClass(/primary/);
  await expect(page.getByRole('button', {name:/recent runs/i})).toContainText('Latest 100 loaded');
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBeTruthy();

  await guide.getByRole('button', { name: 'Start a free simulation' }).click();
  await expect(page.getByRole('heading', { name: 'Start a simulated requirement' })).toBeVisible();
  await expect(guide).toHaveCount(0);

  await page.getByRole('button', { name: 'Close form' }).click();
  await expect(guide).toBeVisible();
  await guide.getByRole('button', { name: 'Dismiss guide' }).click();
  await expect(guide).toHaveCount(0);

  await page.reload();
  await expect(guide).toHaveCount(0);

  await page.getByRole('button', { name: 'Quick start guide', exact: true }).click();
  await expect(guide).toBeVisible();
  await expect(guide).toBeFocused();
});

test('url hash workspace persists across reload, journey strip updates active step, and hides on governance', async ({ page }) => {
  const run = {
    id: 'run-1', title: 'Validate input', requirement: 'Validate payloads',
    criteria: ['Reject bad input'], state: 'awaiting_plan_approval', revision: 1, generation: 1,
    budget: 20, spent: 0, reserved: 0, cycle: 0, plan: ['Step 1'], plan_digest: 'd1',
    candidate: null, evidence: [], events: [],
  };
  await page.route('**/v1/**', async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path === '/v1/health') return route.fulfill({ json: { status: 'ok' } });
    if (path === '/v1/live/status') return route.fulfill({ json: { ready: true } });
    if (path === '/v1/runs') return route.fulfill({ json: [run] });
    if (path === '/v1/runs/run-1') return route.fulfill({ json: run });
    if (path === '/v1/epics') return route.fulfill({ json: { epics: [], queue: [] } });
    if (path === '/v1/backlog') return route.fulfill({ json: { items: [], jobs: [], sessions: [], publish_capability: {} } });
    return route.fulfill({ json: [] });
  });
  await page.goto('/');
  const journey = page.getByRole('navigation', { name: 'SDLC journey' });
  await expect(journey).toBeVisible();
  await expect(journey.locator('[aria-current="step"]')).toContainText('Plan Approval');

  await page.getByRole('button', { name: 'Backlog', exact: true }).click();
  await expect(page).toHaveURL(/#backlog$/);
  await expect(journey.locator('[aria-current="step"]')).toContainText('Backlog & Queue');
  await page.reload();
  await expect(page.getByRole('heading', { name: 'Product backlog', level: 1 })).toBeVisible();

  await page.getByRole('button', { name: 'Repositories', exact: true }).click();
  await expect(page).toHaveURL(/#repositories$/);
  await expect(journey).toHaveCount(0);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBeTruthy();
});

test('interactive KPI card filters awaiting runs and inline cancel avoids native confirm', async ({ page }) => {
  let runA = {
    id: 'run-a', title: 'Needs approval run', requirement: 'Wait for human',
    criteria: ['Pass'], state: 'awaiting_plan_approval', revision: 1, generation: 1,
    budget: 20, spent: 0, reserved: 0, cycle: 0, plan: ['Step'], plan_digest: 'd1',
    candidate: null, evidence: [], events: [],
  };
  const runB = {
    ...runA, id: 'run-b', title: 'Done run', state: 'reviewed',
  };
  let cancelled = false;
  await page.route('**/v1/**', async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path === '/v1/health') return route.fulfill({ json: { status: 'ok' } });
    if (path === '/v1/live/status') return route.fulfill({ json: { ready: false } });
    if (path === '/v1/runs') return route.fulfill({ json: [runA, runB] });
    if (path === '/v1/runs/run-a/commands') {
      cancelled = true;
      runA = { ...runA, state: 'cancelled', revision: 2 };
      return route.fulfill({ json: { status: 'applied' } });
    }
    if (path === '/v1/runs/run-a') return route.fulfill({ json: runA });
    return route.fulfill({ json: runB });
  });
  let dialogFired = false;
  page.on('dialog', () => { dialogFired = true; });

  await page.goto('/');
  await expect(page.locator('.run-item')).toHaveCount(2);
  await page.getByRole('button', { name: /AWAITING HUMAN/ }).click();
  await expect(page.locator('.run-item')).toHaveCount(1);
  await expect(page.locator('.run-item')).toContainText('Needs approval run');

  await page.getByRole('button', { name: 'Cancel run', exact: true }).click();
  await expect(page.getByRole('region', { name: 'Confirm run cancellation' })).toBeVisible();
  await page.getByRole('button', { name: 'Confirm cancel', exact: true }).click();
  expect(dialogFired).toBe(false);
  expect(cancelled).toBe(true);
  await expect(page.locator('.badge')).toHaveText('cancelled');
});

test('backlog and ticket intake jump directly to started runs and guard unsaved edits', async ({ page }) => {
  const targetRun = {
    id: 'run-from-backlog', title: 'Linked run', requirement: 'Run requirement',
    criteria: ['AC'], state: 'awaiting_plan_approval', revision: 1, generation: 1,
    budget: 7, spent: 1, reserved: 0, cycle: 0, plan: ['Step'], plan_digest: 'd1',
    candidate: null, evidence: [], events: [],
  };
  const items = [
    {
      id: 'item-1', state: 'sent_to_sdlc', revision: 1, approved_revision: 1, run_id: 'run-from-backlog',
      draft: { title: 'First ticket', requirement: 'Req 1', acceptance_criteria: ['AC 1'], out_of_scope: '', dependencies: '', constraints: '', questions: [] },
      readiness: { ready: true, status: 'Ready', reasons: [] },
    },
    {
      id: 'item-2', state: 'draft', revision: 1, approved_revision: null,
      draft: { title: 'Second ticket', requirement: 'Req 2', acceptance_criteria: ['AC 2'], out_of_scope: '', dependencies: '', constraints: '', questions: [] },
      readiness: { ready: true, status: 'Ready', reasons: [] },
    },
  ];
  await page.route('**/v1/**', async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path === '/v1/health') return route.fulfill({ json: { status: 'ok' } });
    if (path === '/v1/live/status') return route.fulfill({ json: { ready: true } });
    if (path === '/v1/runs') return route.fulfill({ json: [targetRun] });
    if (path === '/v1/runs/run-from-backlog') return route.fulfill({ json: targetRun });
    if (path === '/v1/backlog') return route.fulfill({ json: { items, jobs: [], sessions: [], publish_capability: {} } });
    if (path === '/v1/tickets/config') return route.fulfill({ json: { revision: 0, mode: 'manual_only', trigger_label: 'ready-for-ai', poll_interval: 60, template: '', watcher: { healthy: true, message: 'ok' } } });
    if (path === '/v1/tickets/intakes') return route.fulfill({ json: [] });
    if (path === '/v1/tickets/github/issues') return route.fulfill({ json: { issues: [{ external_id: '9', key: '#9', title: 'Existing issue', body: 'Body', labels: [], content_digest: 'x', acceptance_criteria: [], readiness: { ready: true, status: 'Ready', reasons: [] }, existing_run: { id: 'run-from-backlog', status: 'awaiting_plan_approval' } }] } });
    return route.fulfill({ json: [] });
  });

  await page.goto('/#backlog');
  await page.getByRole('button', { name: /First ticket/ }).click();
  await page.getByLabel('Ticket title', { exact: true }).fill('Edited unsaved title');
  await page.getByRole('button', { name: /Second ticket/ }).click();
  await expect(page.getByRole('region', { name: 'Unsaved ticket changes' })).toBeVisible();
  await page.getByRole('button', { name: 'Stay on current draft' }).click();
  await expect(page.getByLabel('Ticket title', { exact: true })).toHaveValue('Edited unsaved title');

  await page.getByRole('button', { name: 'Open workflow run →' }).click();
  await expect(page.locator('.run-title')).toHaveText('Linked run');

  await page.getByRole('button', { name: 'Ticket intake', exact: true }).click();
  await page.getByRole('button', { name: 'Browse Open Issues' }).click();
  await page.getByRole('button', { name: 'Open run →' }).click();
  await expect(page.locator('.run-title')).toHaveText('Linked run');
});

test('dark-mode primary button and journey pill contrast meet AA and screenshots fit cleanly', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('sdlc-theme', 'dark'));
  await page.route('**/v1/**', async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path === '/v1/health') return route.fulfill({ json: { status: 'ok' } });
    if (path === '/v1/live/status') return route.fulfill({ json: { ready: false, reason: 'Set key' } });
    return route.fulfill({ json: [] });
  });
  await page.goto('/');
  const ratio = await page.evaluate(() => {
    const css = getComputedStyle(document.documentElement);
    const lum = (name: string) => {
      const color = css.getPropertyValue(name).trim();
      const rgb = color.slice(1).match(/.{2}/g)!.map(v => parseInt(v, 16) / 255).map(v => v <= .04045 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4);
      return rgb[0] * .2126 + rgb[1] * .7152 + rgb[2] * .0722;
    };
    const fg = lum('--primary-ink');
    const bg = lum('--primary-button');
    return (Math.max(fg, bg) + .05) / (Math.min(fg, bg) + .05);
  });
  expect(ratio).toBeGreaterThanOrEqual(4.5);
  await page.screenshot({ path: `../../.artifacts/ux-review-${test.info().project.name}-dark.png`, fullPage: true });
  await page.getByRole('button', { name: 'Switch to light theme' }).click();
  await page.waitForTimeout(250);
  await page.screenshot({ path: `../../.artifacts/ux-review-${test.info().project.name}-light.png`, fullPage: true });
});

test('big screens expand board, lay out 4-column evidence and 4x2 health without wrapping sidebar', async ({ page }) => {
  test.skip(test.info().project.name === 'mobile', 'Desktop big-screen layout test');
  const run = {
    id: 'big-run-1', title: 'Validate retry configuration', requirement: 'Validate retry limits across callers.',
    criteria: ['Reject negative retries'], state: 'ready_for_review', revision: 2, generation: 1,
    budget: 20, spent: 6, reserved: 0, cycle: 0, plan: ['Inspect boundaries', 'Add tests'], plan_digest: 'd1',
    candidate: 'sim-1-0',
    evidence: ['code_review', 'security_review', 'unit_tests', 'regression_tests'].map((kind) => ({
      kind, status: 'passed', tests: kind.endsWith('tests') ? 12 : null, summary: 'Passed', candidate: 'sim-1-0',
    })),
    events: [{ sequence: 1, state: 'ready_for_review', message: 'Ready', timestamp: new Date().toISOString() }],
  };
  const ops = {
    api: { status: 'ok' }, database: { status: 'ok', pgvector: '0.8.0', schema_version: 14 },
    temporal: { status: 'ok' }, live_worker: { status: 'ok' }, ticket_watcher: { status: 'ok' },
    sandbox: { status: 'ok' }, disk: { status: 'ok', free_bytes: 40 * 1024 ** 3, total_bytes: 100 * 1024 ** 3 },
    host_disk: { status: 'warning', free_bytes: 4.2 * 1024 ** 3, total_bytes: 228 * 1024 ** 3 },
    disk_scope: 'Docker runtime',
  };
  await page.route('**/v1/**', async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path === '/v1/health') return route.fulfill({ json: { status: 'ok' } });
    if (path === '/v1/live/status') return route.fulfill({ json: { ready: true, reason: 'Ready' } });
    if (path === '/v1/runs') return route.fulfill({ json: [run] });
    if (path === '/v1/runs/big-run-1') return route.fulfill({ json: run });
    if (path === '/v1/board') return route.fulfill({ json: { runs: [run], items: [] } });
    if (path === '/v1/operations') return route.fulfill({ json: ops });
    return route.fulfill({ json: [] });
  });

  await page.setViewportSize({ width: 2560, height: 1440 });
  await page.goto('/');
  await expect(page.locator('.run-title')).toHaveText('Validate retry configuration');
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBeTruthy();

  const runsNavHeight = await page.getByRole('button', { name: /Workflow runs/ }).evaluate((el) => el.getBoundingClientRect().height);
  expect(runsNavHeight).toBeLessThan(52);

  const evidenceRows = await page.locator('.evidence').evaluateAll((els) => new Set(els.map((e) => Math.round(e.getBoundingClientRect().top))).size);
  expect(evidenceRows).toBe(1);
  await page.screenshot({ path: '../../.artifacts/ux-bigscreen-runs-2560.png', fullPage: true });

  await page.getByRole('button', { name: 'Delivery Board', exact: true }).click();
  await expect(page.locator('.delivery-board')).toBeVisible();
  const boardWidth2560 = await page.locator('.delivery-board').evaluate((el) => el.clientWidth);
  expect(boardWidth2560).toBeGreaterThan(2000);
  await page.screenshot({ path: '../../.artifacts/ux-bigscreen-board-2560.png', fullPage: true });

  await page.getByRole('button', { name: 'System health', exact: true }).click();
  await expect(page.locator('.health-card')).toHaveCount(8);
  const healthRows = await page.locator('.health-card').evaluateAll((els) => new Set(els.map((e) => Math.round(e.getBoundingClientRect().top))).size);
  expect(healthRows).toBe(2);

  await page.setViewportSize({ width: 3440, height: 1440 });
  await page.getByRole('button', { name: 'Delivery Board', exact: true }).click();
  await expect(page.locator('.delivery-board')).toBeVisible();
  const ultrawideBoard = await page.locator('.delivery-board').evaluate((el) => ({ client: el.clientWidth, scroll: el.scrollWidth }));
  expect(ultrawideBoard.scroll).toBeLessThanOrEqual(ultrawideBoard.client + 2);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBeTruthy();
});

test('quick switcher opens with keyboard, navigates workspaces and runs, and closes with Escape', async ({ page }) => {
  const run = {
    id: 'pal-run-1', title: 'Add health metrics', requirement: 'Expose health endpoint.',
    criteria: ['Returns HTTP 200'], state: 'planning', revision: 1, generation: 1,
    budget: 10, spent: 1, reserved: 0, cycle: 0, plan: null, plan_digest: null, candidate: null, evidence: [], events: [],
  };
  await page.route('**/v1/**', async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path === '/v1/health') return route.fulfill({ json: { status: 'ok' } });
    if (path === '/v1/live/status') return route.fulfill({ json: { ready: true } });
    if (path === '/v1/runs') return route.fulfill({ json: [run] });
    if (path === '/v1/runs/pal-run-1') return route.fulfill({ json: run });
    if (path === '/v1/backlog') return route.fulfill({ json: { items: [], jobs: [], sessions: [], publish_capability: {} } });
    return route.fulfill({ json: [] });
  });
  await page.goto('/');
  await expect(page.locator('.run-title')).toHaveText('Add health metrics');
  await page.keyboard.press('Control+k');
  const dialog = page.getByRole('dialog', { name: 'Quick switcher' });
  await expect(dialog).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(dialog).toHaveCount(0);

  await page.keyboard.press('Control+k');
  await dialog.getByRole('searchbox').fill('Product backlog');
  await page.keyboard.press('Enter');
  await expect(page.getByRole('heading', { name: 'Product backlog', level: 1 })).toBeVisible();

  await page.keyboard.press('Control+k');
  await dialog.getByRole('searchbox').fill('Add health metrics');
  await page.keyboard.press('Enter');
  await expect(page.locator('.run-title')).toHaveText('Add health metrics');
});

test('human-gate notification updates tab title and toast jumps to waiting run', async ({ page }) => {
  let run = {
    id: 'gate-run-1', title: 'Implement bounded queue', requirement: 'Limit queue size.',
    criteria: ['Reject overflow'], state: 'planning', revision: 1, generation: 1,
    budget: 10, spent: 1, reserved: 0, cycle: 0, plan: ['Use lock'], plan_digest: 'd1', candidate: null, evidence: [], events: [],
  };
  let polls = 0;
  await page.route('**/v1/**', async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path === '/v1/health') return route.fulfill({ json: { status: 'ok' } });
    if (path === '/v1/live/status') return route.fulfill({ json: { ready: true } });
    if (path === '/v1/runs') {
      polls++;
      if (polls >= 2) run = { ...run, state: 'awaiting_plan_approval', revision: 2 };
      return route.fulfill({ json: [run] });
    }
    if (path === '/v1/runs/gate-run-1') return route.fulfill({ json: run });
    if (path === '/v1/backlog') return route.fulfill({ json: { items: [], jobs: [], sessions: [], publish_capability: {} } });
    return route.fulfill({ json: [] });
  });
  await page.goto('/#backlog');
  await expect(page).toHaveTitle('SDLC Studio · Local workspace');

  const toast = page.getByRole('region', { name: 'Human approval notification' });
  await expect(toast).toBeVisible({ timeout: 6000 });
  await expect(toast).toContainText('Plan ready for your approval');
  await expect(page).toHaveTitle('(1) SDLC Studio · Local workspace');

  await toast.getByRole('button', { name: 'Review now →' }).click();
  await expect(page.locator('.run-title')).toHaveText('Implement bounded queue');
  await expect(toast).toHaveCount(0);
});

test('inline PR summary displays verification count, test total, and SHAs cleanly', async ({ page }) => {
  const prRun = {
    id: 'pr-sum-1', mode: 'live', title: 'Add GET /health', requirement: 'Return ok.',
    criteria: ['HTTP 200'], state: 'pr_opened', revision: 5, generation: 1,
    budget: 7, spent: 5, reserved: 0, cycle: 0, plan: ['Implement endpoint'], plan_digest: 'p1',
    candidate: 'abcdef1234567890abcdef1234567890abcdef12', base: '1234567890abcdef1234567890abcdef12345678',
    repository: 'team/service',
    pr: { number: 14, url: 'https://github.com/team/service/pull/14', candidate: 'abcdef1234567890abcdef1234567890abcdef12' },
    pr_lifecycle: { state: 'pr_open_clean', head: '123abab4567890', base: '1234567890abcdef' },
    local_verification: {candidate: 'abcdef1234567890abcdef1234567890abcdef12', verified: false, passed_checks: 4, required_checks: 5, tests: 24, advisories: 1},
    merge_policy: { mode: 'manual', revision: 1 },
    evidence: [
      { kind: 'unit_tests', status: 'passed', tests: 18, summary: '18 passed', candidate: 'abcdef1' },
      { kind: 'regression_tests', status: 'passed', tests: 6, summary: '6 passed', candidate: 'abcdef1' },
      { kind: 'code_review', status: 'passed', tests: null, summary: 'Clean', candidate: 'abcdef1' },
      { kind: 'security_review', status: 'passed', tests: null, summary: 'Clean', candidate: 'abcdef1', advisories: ['Rate limit public endpoint'] },
    ],
    events: [],
  };
  await page.route('**/v1/**', async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path === '/v1/health') return route.fulfill({ json: { status: 'ok' } });
    if (path === '/v1/live/status') return route.fulfill({ json: { ready: true } });
    if (path === '/v1/runs') return route.fulfill({ json: [prRun] });
    if (path === '/v1/runs/pr-sum-1') return route.fulfill({ json: prRun });
    return route.fulfill({ json: [] });
  });
  await page.goto('/');
  const summary = page.getByRole('region', { name: 'Pull request summary' });
  await expect(summary).toBeVisible();
  await expect(summary).toContainText('PR #14 · Open & clean');
  await expect(summary).toContainText('4/5 required checks passed');
  await expect(summary).toContainText('24 tests executed · 1 advisory');
  await expect(summary).toContainText('Manual merge');
  await expect(summary).toContainText('Candidate abcdef1 · PR head differs · Verification incomplete');
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBeTruthy();
});

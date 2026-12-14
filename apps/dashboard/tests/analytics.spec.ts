import { test, expect } from './fixtures';

function result(mode: string) {
  return {
    mode,
    generated_at: new Date().toISOString(),
    summary: {
      revision_delivery:{counts:{Manual:1},missing:2,rows:[{repository:'owner/repo',ticket:'abcd1234',revision:1,origin:'Manual',attempts:[{id:'original',state:'needs_attention',origin:'Manual',pr:'https://github.com/owner/repo/pull/5'}]}]},
      runs_started: mode === 'live' ? 6 : 2,
      prs_opened: mode === 'live' ? 2 : 1,
      prs_merged: mode === 'live' ? 2 : 1,
      merge_rate: 1.0,
      attempts_per_merged_pr: mode === 'live' ? 3.0 : null,
      verification_pass_rate: 0.75,
      first_pass_rate: 0.5,
      repair_recovery_rate: 0.25,
      median_agent_seconds: 95,
    },
    funnel: [
      { label: 'Runs started', count: mode === 'live' ? 6 : 2 },
      { label: mode === 'live' ? 'Confirmed merges' : 'Demos completed', count: 1 },
    ],
    ticket_flow: [
      { label: 'Approved tickets', count: mode === 'live' ? 3 : 2 },
      { label: mode === 'live' ? 'Confirmed merges' : 'Demos completed', count: mode === 'live' ? 2 : 1 },
    ],
    run_funnel: [
      { label: 'Runs started', count: mode === 'live' ? 6 : 2 },
      { label: mode === 'live' ? 'Confirmed merges' : 'Demos completed', count: mode === 'live' ? 2 : 1 },
    ],
    durations: [
      { label: 'agent_work', mean_seconds: 120, median_seconds: 60, samples: 2 },
      { label: 'human_wait', mean_seconds: null, median_seconds: null, samples: 0 },
    ],
    stage_durations: [
      { key: 'agent_build', label: 'Agent: Plan & Build', mean_seconds: 70, median_seconds: 60, p90_seconds: 110, samples: 2 },
      { key: 'agent_verify', label: 'Agent: Verify & Repair', mean_seconds: 50, median_seconds: 40, p90_seconds: 80, samples: 2 },
      { key: 'human_plan_wait', label: 'Human: Plan Approval Wait', mean_seconds: null, median_seconds: null, samples: 0 },
      { key: 'human_pr_wait', label: 'Human: PR Review & Merge Wait', mean_seconds: 180, median_seconds: 180, p90_seconds: 180, samples: 1 },
    ],
    quality: {
      first_pass: 1,
      verification_attempts: 2,
      first_pass_rate: 0.5,
      repair_recoveries: 1,
      review_blocks: 0,
      failure_reasons: [{ label: 'unit_tests', count: 1 }],
    },
    failure_taxonomy:
      mode === 'live'
        ? [{ code: 'provider_transport_error', label: 'Provider Transport / 5xx', count: 1, run_ids: ['live-fail-503'] }]
        : [],
    telemetry:
      mode === 'live'
        ? [
            {
              role: 'implementer',
              provider: 'anthropic',
              model: 'claude-sonnet-4-6',
              calls: 3,
              reported_tokens: 9000,
              input_tokens: 6000,
              output_tokens: 3000,
              avg_tokens_per_call: 3000,
              estimated_cost_usd: 0.063,
              unreported_calls: 0,
            },
          ]
        : [],
    token_economics:
      mode === 'live'
        ? {
            total_tokens: 9000,
            input_tokens: 6000,
            output_tokens: 3000,
            productive_tokens: 6000,
            in_progress_tokens: 0,
            failed_or_abandoned_tokens: 3000,
            productive_share: 0.667,
            tokens_per_merged_pr: 4500,
            estimated_total_cost_usd: 0.063,
            estimated_cost_per_merged_pr_usd: 0.0315,
          }
        : null,
    model_scorecard:
      mode === 'live'
        ? [
            {
              provider: 'anthropic',
              model: 'claude-sonnet-4-6',
              calls: 3,
              reported_tokens: 9000,
              avg_tokens_per_call: 3000,
              estimated_cost_usd: 0.063,
              runs_touched: 2,
              runs_verified: 2,
              runs_merged: 2,
              runs_failed: 0,
              pass_rate: 1.0,
            },
          ]
        : [],
    daily_trends: [{ date: '2026-12-08', runs_started: 2, verified: 2, prs_merged: 2, failed: 0, tokens: 9000, pass_rate: 1.0 }],
    delivery_ledger: [
      {
        title: '[Search 01] Find tasks',
        latest_run_id: 'live-search-01',
        latest_state: 'pr_merged',
        attempts: 2,
        repairs: 1,
        agent_seconds: 140,
        total_tokens: 9000,
        estimated_cost_usd: 0.063,
        pr_number: 9,
        pr_url: 'https://github.com/example/repo/pull/9',
        merged: true,
      },
    ],
    completed_call_accounting: 3,
    reserved_or_unconfirmed_calls: 0,
    locally_blocked_calls: 2,
    open_intervals: 2,
    invalid_intervals: 0,
    undated_runs: 1,
    notes: ['Missing token records are not zero cost.'],
    truncated: false,
  };
}

test('analytics separates modes, scopes and windows in both themes with v2 drill-down and exports', async ({ page }) => {
  const queries: string[] = [];
  let failed = false;
  await page.route('**/v1/**', async (route) => {
    const url = new URL(route.request().url());
    if (url.pathname === '/v1/analytics') {
      queries.push(url.search);
      return route.fulfill({ status: failed ? 503 : 200, json: result(url.searchParams.get('mode') || 'live') });
    }
    return route.fulfill({
      json: url.pathname === '/v1/health' ? { status: 'ok' } : url.pathname === '/v1/live/status' ? { ready: true } : [],
    });
  });

  await page.goto('/');
  await page.getByRole('button', { name: 'Analytics', exact: true }).click();
  await expect(page.getByText('LIVE ENGINEERING · Confirmed merges are not production deployments')).toBeVisible();
  await expect(page.getByRole('region', { name: 'Executive delivery summary' })).toContainText('75.0%');
  await expect(page.getByRole('region', { name: 'Model performance scorecard' })).toContainText('claude-sonnet-4-6');
  await expect(page.getByRole('region', { name: 'Ticket delivery ledger' })).toContainText('[Search 01] Find tasks');
  await expect(page.getByRole('img', { name: 'Delivery stage counts' })).toContainText('Confirmed merges');

  await expect(page.getByText(/2 blocked locally before dispatch/)).toBeVisible();
  await page.getByText('Inspect revisions and attempts').click();
  await expect(page.getByRole('table',{name:'Revision history'})).toContainText('needs_attention');
  await expect(page.getByRole('link',{name:'Manual PR #5'})).toHaveAttribute('href','https://github.com/owner/repo/pull/5');
  // Switch funnel perspective and drill down into failure taxonomy
  await page.getByRole('button', { name: 'Tickets', exact: true }).click();
  await expect(page.getByRole('img', { name: 'Delivery stage counts' })).toContainText('Approved tickets');
  await page.getByRole('button', { name: /Provider Transport \/ 5xx/ }).click();
  await expect(page.getByRole('region', { name: 'Runs failing from Provider Transport / 5xx' })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Export CSV' })).toBeEnabled();
  await expect(page.getByRole('button', { name: 'Export JSON' })).toBeEnabled();

  for (const theme of ['light', 'dark']) {
    await page.evaluate((t) => (document.documentElement.dataset.theme = t), theme);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBeTruthy();
  }

  await page.getByLabel('Analytics mode').selectOption('simulation');
  await expect(page.getByRole('img', { name: 'Delivery stage counts' })).toContainText('Demos completed');
  await expect(page.getByRole('img', { name: 'Delivery stage counts' })).not.toContainText('Confirmed merges');
  await page.getByLabel('Analytics repository').selectOption('all');
  await page.getByLabel('Analytics window').selectOption('7d');
  await expect.poll(() => queries.at(-1)).toContain('scope=all&window=7d');
  await expect(page.getByText('Not available', { exact: true }).first()).toBeVisible();
  await page.screenshot({ path: `../../.artifacts/analytics-${test.info().project.name}.png`, fullPage: true });

  failed = true;
  await page.getByLabel('Analytics window').selectOption('all');
  await expect(page.getByRole('alert')).toContainText('Analytics unavailable');
  await expect(page.getByRole('img', { name: 'Delivery stage counts' })).toHaveCount(0);
});

test('engineering alerts follow the selected window and remember local thresholds', async ({page}) => {
  await page.route('**/v1/**', async route => {
    const url = new URL(route.request().url());
    if (url.pathname !== '/v1/analytics') return route.fulfill({json: []});
    const at = '2026-12-11T16:00:00Z';
    return route.fulfill({json:{...result('live'), activity:{
      count:1, event_count:1, bucket_seconds:60,
      bins:[{start:at,end:at,blocked:1,repair:0,other:0}],
      alerts:[{at,run_id:'run-1',title:'=Review run',category:'blocked',message:'Independent review blocked publication.\rSee workflow details.'}]
    }}});
  });
  await page.goto('/#analytics');
  const panel = page.getByRole('region',{name:'Engineering alerts'});
  await expect(panel).toContainText('Independent review blocked publication.');
  await page.getByLabel('Analytics window').selectOption('5m');
  await panel.getByText('Alert thresholds',{exact:true}).click();
  await panel.getByLabel('Estimated USD per run').fill('2.50');
  const updated = page.waitForRequest(r=>r.url().includes('budget_usd=2.5') && r.url().includes('window=5m'));
  await panel.getByRole('button',{name:'Apply thresholds'}).click();
  await updated;
  await page.reload();
  await panel.getByText('Alert thresholds',{exact:true}).click();
  await expect(panel.getByLabel('Estimated USD per run')).toHaveValue('2.5');
  await expect(panel.getByRole('img')).toBeVisible();
  const downloaded = page.waitForEvent('download');
  await page.getByRole('button',{name:'Export CSV'}).click();
  const csv = await (await downloaded).createReadStream();
  let contents = '';
  for await (const chunk of csv!) contents += chunk.toString();
  expect(contents).toContain("Alert,'=Review run,");
  expect(contents).toContain('"Independent review blocked publication.\rSee workflow details."');
  expect(await page.evaluate(()=>document.documentElement.scrollWidth <= innerWidth)).toBeTruthy();
});

test('compares local evaluation files only for matching suites and cases', async ({page}) => {
  await page.route('**/v1/**', route => route.fulfill({json: route.request().url().includes('/analytics') ? result('live') : []}));
  await page.goto('/#analytics');
  await page.getByText('Compare evaluation reports').click();
  const input = page.getByLabel('Evaluation reports', {exact:true});
  const file = (name:string, score:number, id:string) => {
    const row = {suite:'planner_quality', mode:'live-local', model:'local', total:1, trials:1,
      cases:[{id}], execution_verified:false, pass_at_1:score, pass_pow_k:score};
    return {name, mimeType:'application/json', buffer:Buffer.from(JSON.stringify({
      gates:{passed:false},results:[row,{...row,suite:'repair_loop'}]
    }))};
  };
  const base = file('base.json',0,'a');
  await input.setInputFiles([base,file('next.json',100,'a')]);
  const table = page.getByRole('table',{name:'next.json'});
  await expect(table).toContainText('+100.0 pp');
  await expect(table).toContainText('Unverified');
  await expect(table).toContainText('Unknown');
  await page.getByText('Swap baseline').click();
  await expect(page.getByRole('table',{name:'base.json'})).toContainText('-100.0 pp');
  await input.setInputFiles([base,file('next.json',100,'b')]);
  await expect(table).not.toContainText(' pp');
  expect(await page.evaluate(()=>document.documentElement.scrollWidth <= innerWidth)).toBeTruthy();
  await page.getByText('Clear reports').click();
  await expect(table).toHaveCount(0);
  await input.setInputFiles({...base,buffer:Buffer.from('{}')});
  await expect(page.getByText(/Could not read reports/)).toBeVisible();
});

test('routing recommendations stay advisory and disappear for truncated cohorts',async ({page})=>{
  let truncated = false;
  await page.route('**/v1/**',route=>route.fulfill({json:route.request().url().includes('/analytics') ? {
    ...result('live'),truncated,routing_candidates:[{repository:'o/r',role:'planner',tickets:3,candidate:'openai/small',alternative:'openai/large',candidate_usd:0.002,alternative_usd:0.01}]
  } : []}));
  await page.goto('/#analytics');
  await page.getByText('Model routing recommendations').click();
  await expect(page.getByText('openai/small · $0.002000')).toBeVisible();
  await expect(page.getByText(/No models have been switched/)).toBeVisible();
  truncated=true;
  await page.reload();
  await page.getByText('Model routing recommendations').click();
  await expect(page.getByText(/Insufficient comparable evidence/)).toBeVisible();
  await expect(page.getByText(/openai\/small/)).toHaveCount(0);
});

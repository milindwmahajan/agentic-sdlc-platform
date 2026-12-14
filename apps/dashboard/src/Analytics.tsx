import { EvaluationReports } from './EvaluationReports';
import React, { useEffect, useState } from 'react';
import { EngineeringAlerts, savedLimits, type Activity } from './EngineeringAlerts';
import { Disclosure } from './Disclosure';
import { Select } from './Select';
import { selectedRepository } from './repository';

type FunnelRow = { label: string; count: number };
type StageDuration = {
  key?: string;
  label: string;
  mean_seconds: number | null;
  median_seconds: number | null;
  p90_seconds?: number | null;
  samples: number;
};
type FailureTaxon = { code: string; label: string; count: number; run_ids: string[] };
type TelemetryRow = {
  role: string;
  provider: string;
  model: string;
  calls: number;
  reported_tokens: number;
  input_tokens?: number;
  output_tokens?: number;
  avg_tokens_per_call?: number;
  estimated_cost_usd?: number | null;
  unreported_calls: number;
  priced_calls?: number;
};
type ScorecardRow = {
  provider: string;
  model: string;
  calls: number;
  reported_tokens: number;
  avg_tokens_per_call: number;
  estimated_cost_usd: number | null;
  runs_touched: number;
  runs_verified: number;
  runs_merged: number;
  runs_failed: number;
  pass_rate: number | null;
};
type DailyRow = {
  date: string;
  runs_started: number;
  verified: number;
  prs_merged: number;
  failed: number;
  tokens: number;
  pass_rate: number | null;
};
type LedgerRow = {
  title: string;
  latest_run_id: string;
  latest_state: string;
  history?: {id:string; started:string|null; state:string; reason:string|null; repairs:number; models:string[]}[];
  attempts: number;
  repairs: number;
  agent_seconds: number;
  total_tokens: number;
  estimated_cost_usd: number | null;
  pr_number?: number | null;
  pr_url?: string | null;
  merged: boolean;
};

function Bars({ rows, title }: { rows: FunnelRow[]; title: string }) {
  const max = Math.max(1, ...rows.map((r) => r.count));
  return (
    <div className="stage-bars" role="img" aria-label={title}>
      {rows.map(r => <div className="stage-bar-row" key={r.label}>
        <span>{r.label}</span><strong>{r.count.toLocaleString()}</strong>
        <div className="stage-track"><i style={{width:`${r.count / max * 100}%`}}/></div>
      </div>)}
    </div>
  );
}

const duration = (n: number | null | undefined) =>
  n === null || n === undefined ? 'Not available' : n < 60 ? `${Math.round(n)} sec` : `${(n / 60).toFixed(1)} min`;

const pctText = (n: number | null | undefined) =>
  n === null || n === undefined ? 'Not available' : `${(n * 100).toFixed(1)}%`;

const usdText = (n: number | null | undefined) =>
  n === null || n === undefined ? '—' : n > 0 && n < 0.0001 ? '< $0.0001' : `$${n.toFixed(n >= 1 ? 2 : 4)}`;

function downloadText(filename: string, content: string, mime: string) {
  const blob = new Blob([content], { type: mime });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}

function csvEscape(v: unknown): string {
  const text = String(v ?? '');
  const s = /^\s*[=+@-]|^[\t\r\n]/.test(text) ? "'" + text : text;
  return /[",\r\n]/.test(s) ? `"${s.replaceAll('"', '""')}"` : s;
}

export function Analytics({ onOpenRun }: { onOpenRun?: (id: string, repository?:string) => void }) {
  const [limits, setLimits] = useState(savedLimits);
  const [mode, setMode] = useState('live');
  const [scope, setScope] = useState('active');
  const [window, setWindow] = useState('30d');
  const [funnelView, setFunnelView] = useState<'all' | 'ticket' | 'run'>('all');
  const [selectedTaxon, setSelectedTaxon] = useState<string | null>(null);
  const [data, setData] = useState<any>(null);
  const [error, setError] = useState('');

  useEffect(() => {
    let stop = false;
    let timer: ReturnType<typeof setTimeout>;
    setData(null);
    setError('');
    setSelectedTaxon(null);
    async function load() {
      try {
        const r = await fetch(`/v1/analytics?mode=${mode}&scope=${scope}&window=${window}&budget_usd=${limits.budget_usd}&repairs=${limits.repairs}&idle_minutes=${limits.idle_minutes}`);
        if (!r.ok) throw Error('Analytics unavailable. Check services and retry.');
        const d = await r.json();
        if (!stop) {
          setData(d);
          setError('');
        }
      } catch (e) {
        if (!stop) setError((e as Error).message);
      } finally {
        if (!stop) timer = setTimeout(load, 15000);
      }
    }
    void load();
    return () => {
      stop = true;
      clearTimeout(timer);
    };
  }, [mode, scope, window, limits]);

  const activeFunnel: FunnelRow[] = !data
    ? []
    : funnelView === 'ticket' && Array.isArray(data.ticket_flow)
      ? data.ticket_flow
      : funnelView === 'run' && Array.isArray(data.run_funnel)
        ? data.run_funnel
        : data.funnel || [];

  const summary = data?.summary;
  const economics = data?.token_economics;
  const partialCost = economics && economics.priced_calls < economics.expected_calls;
  const stageRows: StageDuration[] = data
    ? Array.isArray(data.stage_durations) && data.stage_durations.length
      ? data.stage_durations
      : data.durations || []
    : [];
  const hasP90 = stageRows.some((s) => typeof s.p90_seconds !== 'undefined');
  const taxonomy: FailureTaxon[] = Array.isArray(data?.failure_taxonomy) ? data.failure_taxonomy : [];
  const activeTaxon = taxonomy.find((t) => t.code === selectedTaxon) || null;
  const telemetryRows: TelemetryRow[] = Array.isArray(data?.telemetry) ? data.telemetry : [];
  const scorecardRows: ScorecardRow[] = Array.isArray(data?.model_scorecard) ? data.model_scorecard : [];
  const dailyRows: DailyRow[] = Array.isArray(data?.daily_trends) ? data.daily_trends : [];
  const ledgerRows: LedgerRow[] = Array.isArray(data?.delivery_ledger) ? data.delivery_ledger : [];

  const totalCalls = telemetryRows.reduce((s, r) => s + r.calls, 0);
  const totalReportedTokens = telemetryRows.reduce((s, r) => s + r.reported_tokens, 0);
  const totalMissingTokens = telemetryRows.reduce((s, r) => s + r.unreported_calls, 0);
  const hasInputOutput = telemetryRows.some((r) => (r.input_tokens || 0) + (r.output_tokens || 0) > 0);

  function exportJson() {
    if (!data) return;
    downloadText(`sdlc-analytics-${mode}-${scope}-${window}.json`, JSON.stringify(data, null, 2), 'application/json');
  }

  function exportCsv() {
    if (!data) return;
    const headers = ['Section', 'Item', 'Metric A', 'Metric B', 'Metric C', 'Tokens', 'Est Cost USD'];
    const rows: string[][] = [headers];
    for (const alert of (data.activity as Activity | undefined)?.alerts ?? []) {
      rows.push(['Alert', alert.title, alert.at, alert.category, alert.message, '', '']);
    }
    for (const row of ledgerRows) {
      rows.push([
        'Delivery',
        row.title,
        row.latest_state,
        `${row.attempts} attempts`,
        row.pr_number ? `PR #${row.pr_number}` : '',
        String(row.total_tokens),
        usdText(row.estimated_cost_usd),
      ]);
    }
    for (const row of telemetryRows) {
      rows.push([
        'Telemetry',
        `${row.role} (${row.provider}/${row.model})`,
        `${row.calls} calls`,
        row.avg_tokens_per_call ? `${row.avg_tokens_per_call} avg/call` : '',
        `${row.unreported_calls} missing`,
        String(row.reported_tokens),
        usdText(row.estimated_cost_usd),
      ]);
    }
    downloadText(
      `sdlc-analytics-${mode}-${scope}-${window}.csv`,
      rows.map((line) => line.map(csvEscape).join(',')).join('\n'),
      'text/csv',
    );
  }

  const maxDaily = Math.max(1, ...dailyRows.map((d) => d.runs_started));

  return (
    <section aria-label="Delivery & Quality Analytics" className="analytics-workspace">
      <div className="panel">
        <div className="section-title">
          <div>
            <h2>Delivery &amp; Quality Analytics</h2>
            <p>Recorded delivery evidence · read-only · refreshes every 15 seconds · no model calls</p>
          </div>
          <div className="actions">
            <button type="button" disabled={!data} onClick={exportCsv}>Export CSV</button>
            <button type="button" disabled={!data} onClick={exportJson}>Export JSON</button>
          </div>
        </div>
        <div className="board-tools">
          <label>
            Mode
            <Select aria-label="Analytics mode" value={mode} onChange={(e) => setMode(e.target.value)}>
              <option value="live">Live engineering</option>
              <option value="simulation">Simulations</option>
            </Select>
          </label>
          <label>
            Repository
            <Select aria-label="Analytics repository" value={scope} onChange={(e) => setScope(e.target.value)}>
              <option value="active">Active repository</option>
              <option value="all">All repositories</option>
            </Select>
          </label>
          <label>
            Window
            <Select aria-label="Analytics window" value={window} onChange={(e) => setWindow(e.target.value)}>
              <option value="5m">Last 5 minutes</option>
              <option value="10m">Last 10 minutes</option>
              <option value="15m">Last 15 minutes</option>
              <option value="30m">Last 30 minutes</option>
              <option value="60m">Last 60 minutes</option>
              <option value="7d">Last 7 days</option>
              <option value="30d">Last 30 days</option>
              <option value="all">All time</option>
            </Select>
          </label>
        </div>
        <p className="board-status">
          {mode === 'live'
            ? 'LIVE ENGINEERING · Confirmed merges are not production deployments'
            : 'SIMULATIONS ONLY · No real delivery or paid-model metrics'}
        </p>
        <p>{scope === 'active' ? selectedRepository() : 'All repositories accessible to this operator'}</p>
        {error && (
          <p className="error" role="alert">
            {error} Previously loaded values may be stale.
          </p>
        )}
        <EvaluationReports />
        {!data && !error && <p>Loading analytics…</p>}
        {data && mode === 'live' && Array.isArray(data.funnel) && data.funnel.every((r: any) => r.count === 0) && (
          <div className="notice status-banner">
            <span>No live engineering runs started in this window. Switch to Simulations to inspect demo metrics.</span>
            <button type="button" onClick={() => setMode('simulation')}>
              View simulation analytics
            </button>
          </div>
        )}
      </div>

      {data && (
        <>
          <div className="analytics-kpis" role="region" aria-label="Executive delivery summary">
            <article className="analytics-kpi-card">
              <small>{mode === 'live' ? 'CONFIRMED MERGES' : 'DEMOS COMPLETED'}</small>
              <strong>{summary ? summary.prs_merged : data.funnel?.at(-1)?.count ?? 0}</strong>
              <span>
                {mode === 'live' && summary
                  ? `${summary.prs_opened} verified PRs · ${pctText(summary.merge_rate)} merged`
                  : `${data.funnel?.[1]?.count ?? 0} runs started`}
              </span>
            </article>
            <article className="analytics-kpi-card">
              <small>TEST VERIFICATION PASS RATE</small>
              <strong>
                {summary ? pctText(summary.verification_pass_rate) : pctText(data.quality?.first_pass_rate)}
              </strong>
              <span>
                {pctText(data.quality?.first_pass_rate)} first-pass · {data.quality?.repair_recoveries ?? 0} repaired
              </span>
            </article>
            <article className="analytics-kpi-card">
              <small>{mode === 'live' ? 'ATTEMPTS / MERGED PR' : 'EVALUATED RUNS'}</small>
              <strong>
                {mode === 'live'
                  ? summary?.attempts_per_merged_pr ?? 'Not available'
                  : data.quality?.verification_attempts ?? 0}
              </strong>
              <span>
                {summary ? `${summary.runs_started} runs` : `${data.quality?.review_blocks ?? 0} review blocks`}
              </span>
            </article>
            <article className="analytics-kpi-card">
              <small>MEDIAN AGENT CYCLE</small>
              <strong>{duration(summary?.median_agent_seconds ?? data.durations?.[0]?.median_seconds)}</strong>
              <span>{data.durations?.[0]?.samples ?? 0} runs with timed agent work</span>
            </article>
            <article className="analytics-kpi-card">
              <small>TOKENS &amp; EST. COST</small>
              <strong>{(economics?.total_tokens ?? totalReportedTokens).toLocaleString()}</strong>
              <span>
                {economics?.estimated_total_cost_usd != null
                  ? `Est. ${usdText(economics.estimated_total_cost_usd)}${economics.estimated_cost_per_merged_pr_usd != null ? ` · ${usdText(economics.estimated_cost_per_merged_pr_usd)}/PR` : ''}`
                  : partialCost ? `Priced subtotal ${usdText(economics.priced_subtotal_usd)} · ${economics.priced_calls}/${economics.expected_calls} calls priced`
                  : `${data.completed_call_accounting ?? 0} calls · ${data.reserved_or_unconfirmed_calls ?? 0} reserved`}
              </span>
            </article>
          </div>

          {mode==='live' && summary?.revision_delivery && <RevisionDelivery report={summary.revision_delivery} partial={data.truncated} onOpen={onOpenRun}/>}
          {data.activity && <EngineeringAlerts activity={data.activity} limits={limits} onLimits={setLimits} onOpenRun={onOpenRun}/>}
          <div className="analytics-panels">
            <section className="panel">
              <div className="section-title">
                <h3>Delivery funnel &amp; throughput</h3>
                {(data.ticket_flow || data.run_funnel) && (
                  <div className="filters" role="group" aria-label="Funnel perspective">
                    {([
                      ['all', 'Combined'],
                      ['ticket', 'Tickets'],
                      ['run', 'Runs'],
                    ] as const).map(([key, label]) => (
                      <button
                        key={key}
                        type="button"
                        aria-pressed={funnelView === key}
                        onClick={() => setFunnelView(key)}
                      >
                        {label}
                      </button>
                    ))}
                  </div>
                )}
              </div>
              {data.stage_queue?.length > 0 && <Disclosure title="Inspect runs by current stage">
                <p>Up to 25 runs in this cohort, longest time since the last state event first.</p>
                <div className="analytics-table"><table><thead><tr><th>Run</th><th>Stage</th><th>Elapsed</th></tr></thead><tbody>
                  {data.stage_queue.map((r:{id:string;title:string;state:string;message:string;seconds:number}) =>
                    <tr key={r.id}><th><button type="button" onClick={()=>onOpenRun?.(r.id)}>{r.title}</button></th>
                    <td>{r.state.replaceAll('_',' ')}<small>{r.message}</small></td><td>{duration(r.seconds)}</td></tr>)}
                </tbody></table></div>
              </Disclosure>}
              <Bars title="Delivery stage counts" rows={activeFunnel} />
              <p>
                {funnelView === 'ticket'
                  ? 'Unique ticket delivery outcomes within the selected cohort.'
                  : funnelView === 'run'
                    ? 'Single-unit run attempt execution funnel.'
                    : 'Run cohort by start date. Ticket approvals use approval dates.'}
              </p>
            </section>

            <section className="panel">
              <h3>Cycle time &amp; human-wait breakdown</h3>
              {mode === 'live' && data.diagnostic_timings && <Disclosure title="Model and sandbox timings">
                <p>Recorded operations ending in the selected window, with up to seven days of retained diagnostics. Failures count provider errors or nonzero sandbox exits.</p>
                {data.diagnostic_timings.length ? <div className="analytics-table"><table>
                  <thead><tr><th>Operation</th><th>Samples</th><th>Failures</th><th>Median</th><th>P90</th></tr></thead>
                  <tbody>{data.diagnostic_timings.map((t:{kind:string;role:string;model:string;samples:number;failures:number;median_seconds:number;p90_seconds:number}) =>
                    <tr key={[t.kind,t.role,t.model].join('/')}><th>{t.kind} · {t.role}<small>{t.model}</small></th><td>{t.samples}</td><td>{t.failures}</td>
                    <td>{duration(t.median_seconds)}</td><td>{duration(t.p90_seconds)}</td></tr>)}</tbody>
                </table></div> : <p>No matching diagnostics recorded.</p>}
              </Disclosure>}
              <div className="analytics-table">
                <table>
                  <thead>
                    <tr>
                      <th>Stage</th>
                      <th>Median</th>
                      {hasP90 && <th>P90</th>}
                      <th>Average</th>
                      <th>Runs</th>
                    </tr>
                  </thead>
                  <tbody>
                    {stageRows.map((d) => (
                      <tr key={d.key || d.label}>
                        <th>{d.label === 'agent_work' ? 'Agent work' : d.label === 'human_wait' ? 'Approval / PR wait' : d.label}</th>
                        <td>{duration(d.median_seconds)}</td>
                        {hasP90 && <td>{duration(d.p90_seconds)}</td>}
                        <td>{duration(d.mean_seconds)}</td>
                        <td>{d.samples}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <p>
                Closed intervals only. {data.open_intervals} open and {data.invalid_intervals} invalid intervals
                excluded. PR wait can include CI and integration delays.
              </p>
            </section>

            <section className="panel">
              <h3>Verification quality &amp; failure taxonomy</h3>
              {data.repair_outcomes?.by_attempts?.length > 0 && <Disclosure title="Repair outcomes by attempt count" defaultOpen>
                <p>From first repair to passing the gates for publication: median {duration(data.repair_outcomes.median_seconds)}, P90 {duration(data.repair_outcomes.p90_seconds)}.</p>
                <p>Estimated full-run spend per verified fix: {usdText(data.repair_outcomes.estimated_usd_per_fix)}. Includes unsuccessful and ongoing repair runs. Shown when all observed calls are priced.</p>
                <div className="analytics-table"><table><thead><tr><th>Repair attempts</th><th>Runs</th><th>Passed gates</th><th>Stopped before passing</th></tr></thead>
                <tbody>{data.repair_outcomes.by_attempts.map((g:{attempts:number;runs:number;passed:number;stopped:number}) =>
                  <tr key={g.attempts}><th>{g.attempts}</th><td>{g.runs}</td><td>{g.passed}</td><td>{g.stopped}</td></tr>)}</tbody></table></div>
              </Disclosure>}
              <dl className="analytics-metrics">
                <div>
                  <dt>First-pass verification</dt>
                  <dd>{pctText(data.quality.first_pass_rate)}</dd>
                  <small>
                    {data.quality.first_pass} of {data.quality.verification_attempts} evaluated runs
                  </small>
                </div>
                <div>
                  <dt>Recovered after repair</dt>
                  <dd>{data.quality.repair_recoveries}</dd>
                </div>
                <div>
                  <dt>Independent review blocks</dt>
                  <dd>{data.quality.review_blocks}</dd>
                </div>
              </dl>
              {taxonomy.length > 0 ? (
                <div className="taxonomy-list" role="region" aria-label="Stopped run root causes">
                  {taxonomy.map((t) => {
                    const maxT = Math.max(1, taxonomy[0]?.count || 1);
                    return (
                      <button
                        key={t.code}
                        type="button"
                        className="taxonomy-row"
                        aria-pressed={selectedTaxon === t.code}
                        onClick={() => setSelectedTaxon(selectedTaxon === t.code ? null : t.code)}
                      >
                        <span>{t.label}</span>
                        <span className="taxonomy-bar">
                          <span style={{ width: `${Math.round((t.count / maxT) * 100)}%` }} />
                        </span>
                        <strong>{t.count}</strong>
                      </button>
                    );
                  })}
                </div>
              ) : (
                <>
                  <Bars title="Recorded failure reasons (runs)" rows={data.quality.failure_reasons} />
                  {!data.quality.failure_reasons.length && <p>No retained failure reasons in this cohort.</p>}
                </>
              )}
              {activeTaxon && (
                <div className="notice taxonomy-drilldown" role="region" aria-label={`Runs failing from ${activeTaxon.label}`}>
                  <strong>{activeTaxon.label} ({activeTaxon.run_ids.length} runs)</strong>
                  <div className="actions">
                    {activeTaxon.run_ids.slice(0, 8).map((id) => (
                      <button key={id} type="button" onClick={() => onOpenRun?.(id)}>
                        Run {id.slice(-8)} →
                      </button>
                    ))}
                  </div>
                </div>
              )}
            </section>

            <section className="panel">
              <h3>Token economics &amp; role telemetry</h3>
              <p>USD estimates use the December 11, 2026 standard text API rate card and reported token usage. Account discounts, taxes, and tool fees are excluded. A dash means the estimate is unavailable.</p>
              {data.locally_blocked_calls > 0 && <p>{data.locally_blocked_calls} blocked locally before dispatch. These agent calls are excluded from spend.</p>}
              {partialCost && <p className="cost-coverage">Partial coverage · {economics.priced_calls} of {economics.expected_calls} calls priced. Known subtotal {usdText(economics.priced_subtotal_usd)}.</p>}
              <p>
                {data.completed_call_accounting} completed call accounting · {data.reserved_or_unconfirmed_calls}{' '}
                reserved/unconfirmed calls.
                {hasInputOutput && economics
                  ? ` Input: ${economics.input_tokens.toLocaleString()} · Output: ${economics.output_tokens.toLocaleString()}.`
                  : ''}
              </p>
              {economics && economics.total_tokens > 0 && (
                <div className="spend-split" aria-label="Token spend outcome distribution">
                  <div className="spend-bar">
                    <span
                      className="spend-productive"
                      style={{ width: `${Math.round((economics.productive_tokens / economics.total_tokens) * 100)}%` }}
                      title={`Merged PRs: ${economics.productive_tokens.toLocaleString()}`}
                    />
                    <span
                      className="spend-progress"
                      style={{ width: `${Math.round((economics.in_progress_tokens / economics.total_tokens) * 100)}%` }}
                      title={`In progress: ${economics.in_progress_tokens.toLocaleString()}`}
                    />
                    <span
                      className="spend-failed"
                      style={{
                        width: `${Math.round((economics.failed_or_abandoned_tokens / economics.total_tokens) * 100)}%`,
                      }}
                      title={`Stopped/retried: ${economics.failed_or_abandoned_tokens.toLocaleString()}`}
                    />
                  </div>
                  <small>
                    Merged PRs: {economics.productive_tokens.toLocaleString()} (
                    {pctText(economics.productive_share)}) · In-progress:{' '}
                    {economics.in_progress_tokens.toLocaleString()} · Stopped/retried:{' '}
                    {economics.failed_or_abandoned_tokens.toLocaleString()}
                  </small>
                </div>
              )}
              <div className="analytics-table">
                <table>
                  <thead>
                    <tr>
                      <th>Role / provider / model</th>
                      <th>Calls</th>
                      <th>Reported tokens</th>
                      <th>Avg/call</th>
                      <th>Est. USD</th>
                      <th>Missing</th>
                    </tr>
                  </thead>
                  <tbody>
                    {telemetryRows.map((r) => (
                      <tr key={`${r.role}/${r.provider}/${r.model}`}>
                        <th>
                          {r.role.replaceAll('_', ' ')}
                          <small>
                            {r.provider} / {r.model}
                          </small>
                        </th>
                        <td>{r.calls}</td>
                        <td>{r.reported_tokens.toLocaleString()}</td>
                        <td>{(r.avg_tokens_per_call ?? (r.calls ? Math.round(r.reported_tokens / r.calls) : 0)).toLocaleString()}</td>
                        <td>{usdText(r.estimated_cost_usd)}{r.priced_calls != null && <small>{r.priced_calls}/{r.calls} calls priced</small>}</td>
                        <td>{r.unreported_calls}</td>
                      </tr>
                    ))}
                  </tbody>
                  {telemetryRows.length > 0 && (
                    <tfoot>
                      <tr>
                        <th>Total</th>
                        <td>{totalCalls}</td>
                        <td>{totalReportedTokens.toLocaleString()}</td>
                        <td>{totalCalls ? Math.round(totalReportedTokens / totalCalls).toLocaleString() : 0}</td>
                        <td>{usdText(economics?.estimated_total_cost_usd)}</td>
                        <td>{totalMissingTokens}</td>
                      </tr>
                    </tfoot>
                  )}
                </table>
              </div>
              {!telemetryRows.length && <p>No reported model usage for this cohort.</p>}
            </section>
          </div>

          {scorecardRows.length > 0 && (
            <section className="panel" aria-label="Model performance scorecard">
              <h3>Model performance scorecard</h3>
              {mode === 'live' && <Disclosure title="Model routing recommendations">
                <p>Compare average role spend per run on at least three distinct tickets in the same repository. Each ticket revision and base commit counts equally. All compared runs must pass every verification gate and report complete pricing.</p>
                {!data.truncated && data.routing_candidates?.length ? <>
                  <div className="analytics-table"><table><thead><tr><th>Role / Repository</th><th>Tickets</th><th>Candidate for trial</th><th>Next lowest cost</th></tr></thead>
                    <tbody>{data.routing_candidates.map((r:{repository:string;role:string;tickets:number;candidate:string;alternative:string;candidate_usd:number;alternative_usd:number}) =>
                      <tr key={r.repository + ':' + r.role}><th>{r.role}<small>{r.repository}</small></th><td>{r.tickets}</td>
                        <td>{r.candidate} · ${r.candidate_usd.toFixed(6)}</td><td>{r.alternative} · ${r.alternative_usd.toFixed(6)}</td></tr>)}</tbody>
                  </table></div>
                  <p>Run outcomes reflect the whole team of agents. Validate on fresh tickets before changing defaults. No models have been switched.</p>
                </> : <p>Insufficient comparable evidence. Keep current role settings.</p>}
              </Disclosure>}
              {data.matched_tasks && <Disclosure title="Compare models on the same ticket">
                <p>Matched by repository, approved ticket revision, base commit, and agent role. Verification is the final run outcome.</p>
                {data.matched_tasks.length ? <div className="analytics-table"><table><thead><tr><th>Ticket / role</th><th>Model</th><th>Verified runs</th><th>Calls</th><th>Role spend</th></tr></thead>
                  <tbody>{data.matched_tasks.map((r:{repository:string;ticket:string;revision:number;base:string;title:string;role:string;provider:string;model:string;verified:number;runs:number;calls:number;cost:number|null}) =>
                    <tr key={[r.repository,r.ticket,r.revision,r.base,r.role,r.provider,r.model].join('/')}><th>{r.title}<small>{r.role} · rev {r.revision} · {r.base.slice(0,8)}</small></th>
                    <td>{r.model}</td><td>{r.verified}/{r.runs}</td><td>{r.calls}</td><td>{usdText(r.cost)}</td></tr>)}</tbody></table></div> :
                    <p>No matching ticket revision and base commit used multiple models for the same role in this cohort.</p>}
              </Disclosure>}
              <p>Run outcomes are shared by all participating models. Compare roles on matched tasks before attributing a pass or failure to one model.</p>
              <div className="analytics-table">
                <table>
                  <thead>
                    <tr>
                      <th>Model</th>
                      <th>Calls</th>
                      <th>Avg tok/call</th>
                      <th>Est. USD</th>
                      <th>Runs verified</th>
                      <th>Pass rate</th>
                      <th>Merged</th>
                      <th>Stopped</th>
                    </tr>
                  </thead>
                  <tbody>
                    {scorecardRows.map((m) => (
                      <tr key={`${m.provider}/${m.model}`}>
                        <th>
                          {m.model}
                          <small>{m.provider}</small>
                        </th>
                        <td>{m.calls}</td>
                        <td>{m.avg_tokens_per_call.toLocaleString()}</td>
                        <td>{usdText(m.estimated_cost_usd)}</td>
                        <td>
                          {m.runs_verified} / {m.runs_touched}
                        </td>
                        <td>{pctText(m.pass_rate)}</td>
                        <td>{m.runs_merged}</td>
                        <td>{m.runs_failed}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
          )}

          {dailyRows.length > 0 && !window.endsWith('m') && (
            <section className="panel" aria-label="Daily delivery trends">
              <h3>Outcomes by run start date</h3>
              <div className="analytics-table">
                <svg
                  className="analytics-trend-chart" style={{minWidth: Math.max(320, dailyRows.length * 54)}}
                  viewBox={`0 0 ${Math.max(400, dailyRows.length * 64)} 140`}
                  role="img"
                  aria-label="Runs started and subsequently merged by UTC start date"
                >
                  <title>Runs started and subsequently merged by UTC start date</title>
                  {dailyRows.map((d, i) => {
                    const x = i * 64 + 12;
                    const hRuns = (d.runs_started / maxDaily) * 84;
                    const hMerged = (d.prs_merged / maxDaily) * 84;
                    return (
                      <g key={d.date}>
                        <rect x={x} y={96 - hRuns} width="18" height={hRuns} rx="3" className="trend-runs" />
                        {hMerged > 0 && (
                          <rect x={x + 20} y={96 - hMerged} width="18" height={hMerged} rx="3" className="trend-merged" />
                        )}
                        <text x={x} y="114">{d.date.slice(5)}</text>
                        <text x={x} y="130">
                          {d.runs_started}/{d.prs_merged}
                        </text>
                      </g>
                    );
                  })}
                </svg>
              </div>
              <p>Grouped by UTC start date. Blue shows runs started. Green shows how many of those runs subsequently merged.</p>
            </section>
          )}

          {ledgerRows.length > 0 && (
            <section className="panel" aria-label="Ticket delivery ledger">
              <h3>Ticket &amp; PR delivery ledger</h3>
              <div className="analytics-table">
                <table>
                  <thead>
                    <tr>
                      <th>Ticket</th>
                      <th>Latest status</th>
                      <th>Attempts</th>
                      <th>Repairs</th>
                      <th>Agent time</th>
                      <th>Tokens</th>
                      <th>Est. USD</th>
                      <th>PR / Run</th>
                    </tr>
                  </thead>
                  <tbody>
                    {ledgerRows.map((row) => (
                      <tr key={row.latest_run_id}>
                        <th>{row.title}{!!row.history?.length && <Disclosure title="Attempt history">
                          {row.history.map(h => <p key={h.id}><button type="button" onClick={()=>onOpenRun?.(h.id)}>{h.started ? new Date(h.started).toLocaleString() : h.id}</button>
                          <small>{h.state.replaceAll('_',' ')} · {h.repairs} repairs{h.reason && ' · '+h.reason}{h.models.length>0 && ' · '+h.models.join(', ')}</small></p>)}
                          {row.attempts > row.history.length && <small>Latest {row.history.length} attempts shown</small>}
                        </Disclosure>}</th>
                        <td>{row.latest_state.replaceAll('_', ' ')}</td>
                        <td>{row.attempts}</td>
                        <td>{row.repairs}</td>
                        <td>{duration(row.agent_seconds)}</td>
                        <td>{row.total_tokens.toLocaleString()}</td>
                        <td>{usdText(row.estimated_cost_usd)}</td>
                        <td className="actions">
                          {row.pr_url && row.pr_number && (
                            <a href={row.pr_url} target="_blank" rel="noreferrer">
                              PR #{row.pr_number} ↗
                            </a>
                          )}
                          {onOpenRun && (
                            <button type="button" onClick={() => onOpenRun(row.latest_run_id)}>
                              Open run →
                            </button>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
          )}

          <div className="panel">
            {data.truncated && (
              <p className="warning">Snapshot limit {data.limit} reached. These metrics are partial.</p>
            )}
            <p>
              {data.undated_runs} runs have no valid start timestamp; excluded from dated windows. Last calculated:{' '}
              {new Date(data.generated_at).toLocaleString()}.
            </p>
            <Disclosure title={`Metric definitions & evidence boundaries (${data.notes.length} notes)`}>
              <ul>
                {data.notes.map((n: string) => (
                  <li key={n}>{n}</li>
                ))}
              </ul>
            </Disclosure>
          </div>
        </>
      )}
    </section>
  );
}

type DeliveryReport = {
  counts: Record<string, number>;
  missing: number;
  rows: {repository:string; ticket:string; revision:number; origin:string;
    attempts:{id:string; state:string; origin:string|null; pr:string|null}[]}[];
};
function RevisionDelivery({report,partial,onOpen}:{report:DeliveryReport;partial:boolean;onOpen?:(id:string,repository:string)=>void}) {
  const [limit,setLimit]=useState(20);
  return <section className="panel" aria-label="Delivery by approved revision">
    <h2>Delivery by approved revision</h2>
    <p>{partial && <strong>Partial history. </strong>}{report.rows.length} revisions · {report.missing} attempts without a complete revision ID. Only attempts in this window count.</p>
    <p>{['Studio','Manual','Mixed','Unknown','No merge'].map(k=>k+' '+(report.counts[k]||0)).join(' · ')}</p>
    <p className="helper">Studio published the PR. Manual means an owner linked the merge. Neither proves the change was deployed.</p>
    {report.rows.length>0 && <details><summary>Inspect revisions and attempts</summary>
      <div className="analytics-table"><table aria-label="Revision history">
        <thead><tr><th>Ticket</th><th>Merge origin</th><th>Automation history</th></tr></thead>
        <tbody>{report.rows.slice(0,limit).map(r=><tr key={[r.repository,r.ticket,r.revision].join(':')}>
          <th>{r.repository} · BL-{r.ticket.slice(0,8)} v{r.revision}</th><td>{r.origin}</td>
          <td>{r.attempts.map(a=><div key={a.id}>
            <button type="button" onClick={()=>onOpen?.(a.id,r.repository)}>{a.state} · {a.id.slice(-8)}</button>
            {a.pr?.startsWith('https://github.com/') && <a href={a.pr} rel="noreferrer" target="_blank"> {a.origin} PR #{a.pr.split('/').pop()}</a>}
          </div>)}</td>
        </tr>)}</tbody>
      </table></div>
      {limit<report.rows.length && <button onClick={()=>setLimit(limit+20)}>Show more revisions</button>}
    </details>}
  </section>;
}

import React, { useEffect, useState } from 'react';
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
    <svg className="analytics-chart" viewBox={`0 0 560 ${Math.max(50, rows.length * 42)}`} role="img" aria-label={title}>
      <title>{title}</title>
      {rows.map((r, i) => (
        <g key={r.label}>
          <text x="0" y={i * 42 + 21}>{r.label}</text>
          <rect x="220" y={i * 42 + 6} width={Math.max(0, (r.count / max) * 280)} height="22" rx="4" />
          <text x="515" y={i * 42 + 22}>{r.count}</text>
        </g>
      ))}
    </svg>
  );
}

const duration = (n: number | null | undefined) =>
  n === null || n === undefined ? 'Not available' : n < 60 ? `${Math.round(n)} sec` : `${(n / 60).toFixed(1)} min`;

const pctText = (n: number | null | undefined) =>
  n === null || n === undefined ? 'Not available' : `${(n * 100).toFixed(1)}%`;

const usdText = (n: number | null | undefined) =>
  n === null || n === undefined ? '—' : `$${n.toFixed(n >= 1 ? 2 : 4)}`;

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
  const s = String(v ?? '');
  return /[",\n]/.test(s) ? `"${s.replaceAll('"', '""')}"` : s;
}

export function Analytics({ onOpenRun }: { onOpenRun?: (id: string) => void }) {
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
        const r = await fetch(`/v1/analytics?mode=${mode}&scope=${scope}&window=${window}`);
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
  }, [mode, scope, window]);

  const activeFunnel: FunnelRow[] = !data
    ? []
    : funnelView === 'ticket' && Array.isArray(data.ticket_flow)
      ? data.ticket_flow
      : funnelView === 'run' && Array.isArray(data.run_funnel)
        ? data.run_funnel
        : data.funnel || [];

  const summary = data?.summary;
  const economics = data?.token_economics;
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
        {!data && !error && <p>Loading analytics…</p>}
        {data && mode === 'live' && Array.isArray(data.funnel) && data.funnel.every((r: any) => r.count === 0) && (
          <div className="notice status-banner">
            <span>No live engineering runs recorded in this window yet. Switch to Simulations to inspect demo metrics.</span>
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
              <small>VERIFICATION PASS RATE</small>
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
              <span>{data.durations?.[0]?.samples ?? 0} closed runs</span>
            </article>
            <article className="analytics-kpi-card">
              <small>TOKENS &amp; EST. COST</small>
              <strong>{(economics?.total_tokens ?? totalReportedTokens).toLocaleString()}</strong>
              <span>
                {economics?.estimated_total_cost_usd != null
                  ? `Est. ${usdText(economics.estimated_total_cost_usd)} · ${usdText(economics.estimated_cost_per_merged_pr_usd)}/PR`
                  : `${data.completed_call_accounting ?? 0} calls · ${data.reserved_or_unconfirmed_calls ?? 0} reserved`}
              </span>
            </article>
          </div>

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
                        <td>{usdText(r.estimated_cost_usd)}</td>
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
              <p>Cross-run pass rates and estimated reference cost per model (requires ≥1 live run with usage).</p>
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

          {dailyRows.length > 0 && (
            <section className="panel" aria-label="Daily delivery trends">
              <h3>Daily throughput &amp; merge trend</h3>
              <div className="analytics-table">
                <svg
                  className="analytics-trend-chart"
                  viewBox={`0 0 ${Math.max(400, dailyRows.length * 64)} 140`}
                  role="img"
                  aria-label="Daily runs started and PRs merged"
                >
                  <title>Daily runs started and PRs merged</title>
                  {dailyRows.map((d, i) => {
                    const x = i * 64 + 12;
                    const hRuns = Math.max(4, Math.round((d.runs_started / maxDaily) * 84));
                    const hMerged = d.prs_merged ? Math.max(4, Math.round((d.prs_merged / maxDaily) * 84)) : 0;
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
              <p>Blue: runs started · Green: PRs merged (labels show date and started/merged counts).</p>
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
                        <th>{row.title}</th>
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

import React, { useState } from 'react';
import { Disclosure } from './Disclosure';

type Row = {
  suite: string; model: string; mode: string; trials: number; total: number;
  execution_verified: boolean; pass_at_1: number; pass_pow_k: number;
  estimated_cost_usd?: number | null; p50_latency_ms?: number | null;
  cases: { id: string }[];
};
type Report = { name: string; passed: boolean; rows: Row[] };
const executionSuites = new Set(['implementer_e2e', 'test_author_mutation', 'repair_loop']);
const verified = (row: Row) => !executionSuites.has(row.suite) || row.execution_verified;
const label = (v: unknown) => typeof v === 'string' && v.trim().length > 0 && v.length <= 200;
const metric = (v: number) => Number.isFinite(v) && v >= 0;

async function readReport(file: File): Promise<Report> {
  if (file.size > 5 * 1024 * 1024) throw Error();
  const { results, gates } = JSON.parse(await file.text());
  if (!Array.isArray(results) || !results.length || results.length > 50 || typeof gates?.passed !== 'boolean') throw Error();
  const rows = results.map((r: Row) => {
    if (!label(r.suite) || !label(r.model) || !['dry-run', 'live-local', 'live'].includes(r.mode)
      || typeof r.execution_verified !== 'boolean' || !Number.isSafeInteger(r.trials) || r.trials < 1
      || ![r.pass_at_1, r.pass_pow_k].every(v => metric(v) && v <= 100)
      || ![r.estimated_cost_usd, r.p50_latency_ms].every(v => v == null || metric(v))
      || !Array.isArray(r.cases) || !r.total || r.total !== r.cases.length || !r.cases.every(c => label(c.id))
      || new Set(r.cases.map(c => c.id)).size !== r.total) throw Error();
    return r;
  });
  return { name: file.name, passed: gates.passed, rows };
}

function delta(row: Row, baseline: Row[]) {
  const ids = (r: Row) => JSON.stringify(r.cases.map(c => c.id).sort());
  const key = ids(row);
  const matches = baseline.filter(b => b.mode === row.mode && b.suite === row.suite && b.trials === row.trials
    && b.execution_verified === row.execution_verified && ids(b) === key);
  if (!verified(row) || matches.length !== 1) return '—';
  const diff = row.pass_at_1 - matches[0].pass_at_1;
  return (diff > 0 ? '+' : '') + diff.toFixed(1) + ' pp';
}

export function EvaluationReports() {
  const [reports, setReports] = useState<Report[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(false);
  async function load(input: HTMLInputElement) {
    const files = Array.from(input.files ?? []);
    input.value = '';
    if (!files.length) return;
    setBusy(true);
    setError(false);
    setReports([]);
    try {
      if (files.length > 2) throw Error();
      setReports(await Promise.all(files.map(readReport)));
    } catch {
      setError(true);
    } finally {
      setBusy(false);
    }
  }
  return <Disclosure title="Compare evaluation reports">
    <p>Open one or two JSON files from scripts/run_evals.py --json-out. Files stay in this tab and are independent of dashboard filters. Limit 5 MiB each.</p>
    <label>Evaluation reports<input type="file" className="evaluation-input" accept=".json" multiple disabled={busy} onChange={e => load(e.currentTarget)} /></label>
    {busy && <p role="status">Reading reports…</p>}
    {error && <p role="alert">Could not read reports. Choose up to two valid evaluation files within the size limit.</p>}
    {reports.length > 0 && <>
      <p>Dry runs use fixtures. Pass@1 averages the success rate across cases and trials. Unverified suites lack execution evidence. Gate results come from the imported files.</p>
      {reports.length === 2 && <p>Pass@1 differences use the first file as baseline when suite, case IDs, mode, execution status and trial count match uniquely. Check dataset revisions before drawing conclusions.</p>}
      {reports.map(({name, passed, rows}, index) => <div key={index}>
        <h3 className="evaluation-name">{index ? 'Comparison' : 'Baseline'} · {name} · Gate {passed ? 'passed' : 'failed'}</h3>
        <div className="analytics-table" tabIndex={0}><table aria-label={name}>
          <thead><tr><th>Suite / Model</th><th>Mode</th><th>Cases × Trials</th><th>Pass@1</th><th>All trials pass</th>
            {index === 1 && <th>Pass@1 change</th>}<th>Median latency</th><th>Est. USD</th></tr></thead>
          <tbody>{rows.map((r,i) => <tr key={i}>
            <th scope="row">{r.suite}<small>{r.model}</small></th><td>{r.mode}</td><td>{r.total} × {r.trials}</td>
            <td>{verified(r) ? r.pass_at_1 + '%' : 'Unverified'}</td><td>{verified(r) ? r.pass_pow_k + '%' : '—'}</td>
            {index === 1 && <td>{delta(r, reports[0].rows)}</td>}
            <td>{r.p50_latency_ms == null || r.mode === 'dry-run' ? '—' : r.p50_latency_ms + ' ms'}</td>
            <td>{r.estimated_cost_usd == null ? 'Unknown' : r.estimated_cost_usd.toFixed(5)}</td>
          </tr>)}</tbody>
        </table></div>
      </div>)}
      {reports.length === 2 && <button onClick={() => setReports([...reports].reverse())}>Swap baseline</button>}
      <button onClick={() => setReports([])}>Clear reports</button>
    </>}
  </Disclosure>;
}

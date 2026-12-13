import React, { useState } from 'react';
import { Disclosure } from './Disclosure';

export type Limits = { budget_usd: number; repairs: number; idle_minutes: number };
const defaults: Limits = { budget_usd: 1, repairs: 2, idle_minutes: 15 };
const storageKey = 'sdlc.analytics.alert-limits.v1';

export function savedLimits(): Limits {
  try {
    const stored = JSON.parse(localStorage.getItem(storageKey) || 'null');
    if (stored && Number.isFinite(stored.budget_usd) && stored.budget_usd > 0 && stored.budget_usd <= 1e6 &&
        Number.isInteger(stored.repairs) && stored.repairs >= 1 && stored.repairs <= 1000 &&
        Number.isInteger(stored.idle_minutes) && stored.idle_minutes >= 1 && stored.idle_minutes <= 525600) return stored;
  } catch { /* Browser storage is optional. */ }
  return defaults;
}

type Alert = { run_id: string; title: string; at: string; category: string; message: string };
type Bin = { start: string; end: string; blocked: number; repair: number; other: number };
export type Activity = { count: number; alerts: Alert[]; event_count: number; bucket_seconds: number; bins: Bin[] };
const series = ['other', 'repair', 'blocked'] as const;
const labels = { other: 'Other events', repair: 'Repair entries', blocked: 'Blockers' };

export function EngineeringAlerts({ activity, limits, onLimits, onOpenRun }: {
  activity: Activity; limits: Limits; onLimits: (value: Limits) => void; onOpenRun?: (id: string) => void;
}) {
  const [page, setPage] = useState(0);
  const bins = activity.bins;
  const peak = Math.max(0, ...bins.map(b => b.other + b.repair + b.blocked));
  const max = Math.max(1, peak);
  const date = (s: string) => new Date(s).toLocaleString();
  const formatTick = (s: string) => activity.bucket_seconds === 60
    ? new Date(s).toLocaleTimeString([], {hour:'2-digit', minute:'2-digit'})
    : new Date(s).toLocaleDateString([], {month:'short', day:'numeric'});
  const pages = Math.max(1, Math.ceil(activity.alerts.length / 6));
  const current = Math.min(page, pages - 1);
  return <section className="panel engineering-alerts" aria-label="Engineering alerts">
    <div className="section-title"><h3>Engineering alerts</h3><span>{activity.count} alerts</span></div>
    <p>Recorded events use the selected time window. Delay alerts show working runs currently overdue.</p>
    <figure className="activity-figure">
      <figcaption>Run activity over time · {activity.event_count.toLocaleString()} events</figcaption>
      <div className="activity-plot">
        <div className="activity-axis-y" aria-hidden="true"><span>{max}</span><span>0</span></div>
        <svg viewBox="0 0 600 100" preserveAspectRatio="none" role="img" aria-label={'Event counts over time, peak ' + peak + ' per interval'}>
        {bins.map((b,i) => {
          let sum = 0;
          const step = 600 / bins.length;
          return <g key={b.start}><title>{date(b.start)} – {date(b.end)} · {b.blocked} blockers, {b.repair} repairs, {b.other} other events</title>
            {series.map(key => {
              sum += b[key];
              return <rect key={key} className={'series-' + key} x={i * step + step * .12}
                y={100 - sum / max * 100} width={step * .76} height={b[key] / max * 100}/>;
            })}</g>;
        })}
        </svg>
        {bins.length > 0 && <div className="activity-axis-x"><span>{formatTick(bins[0].start)}</span><span>{formatTick(bins[bins.length-1].end)}</span></div>}
      </div>
      <div className="activity-legend">{series.map(k => <span key={k}><i className={'series-' + k}/>{labels[k]}</span>)}</div>
    </figure>
    <Disclosure title="Alert thresholds">
      <form className="board-tools" onSubmit={e => {
        e.preventDefault();
        const fields = new FormData(e.currentTarget);
        const next = {budget_usd:Number(fields.get('budget')), repairs:Number(fields.get('repairs')), idle_minutes:Number(fields.get('idle'))};
        try { localStorage.setItem(storageKey, JSON.stringify(next)); } catch { /* Apply for this session. */ }
        onLimits(next);
      }}>
        <label>Estimated USD per run<input name="budget" type="number" min=".01" max="1000000" step=".01" required defaultValue={limits.budget_usd}/></label>
        <label>Repair attempt<input name="repairs" type="number" min="1" max="1000" required defaultValue={limits.repairs}/></label>
        <label>Minutes without progress<input name="idle" type="number" min="1" max="525600" required defaultValue={limits.idle_minutes}/></label>
        <button type="submit">Apply thresholds</button>
      </form>
      <p>Budget alerts use cumulative priced usage for runs with activity in the window. Preferences apply in this browser.</p>
    </Disclosure>
    {activity.count === 0 ? <p>No engineering alerts for this selection.</p> : <>
      <ol className="engineering-alert-list">{activity.alerts.slice(current*6, current*6+6).map((a,i) =>
        <li key={a.run_id + a.at + a.category + i}><div><strong>{a.title}</strong><p>{a.message}</p>
          <small><span className="alert-category" data-kind={a.category}>{a.category}</span> <time dateTime={a.at}>{date(a.at)}</time></small></div>
          {onOpenRun && <button type="button" onClick={()=>onOpenRun(a.run_id)}>Open run</button>}
        </li>)}</ol>
      {pages > 1 && <div className="actions"><button disabled={current===0} onClick={()=>setPage(current-1)}>Previous</button>
        <span>Page {current+1} of {pages}{activity.count>activity.alerts.length ? ' · latest 100 alerts' : ''}</span>
        <button disabled={current+1===pages} onClick={()=>setPage(current+1)}>Next</button></div>}
    </>}
  </section>;
}

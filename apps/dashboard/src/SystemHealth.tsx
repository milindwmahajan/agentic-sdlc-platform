import {Disclosure} from './Disclosure';
import React, {useEffect, useState} from 'react';
type Health = Record<string, any>;
function healthStatus(status: string) {
 if (status === 'ok') return {tone: 'healthy', icon: '✓', label: 'Healthy'};
 if (['blocked', 'unhealthy', 'unavailable', 'failed'].includes(status)) return {tone: 'critical', icon: '×', label: status};
 if (['warning', 'degraded', 'stale'].includes(status)) return {tone: 'caution', icon: '!', label: status};
 return {tone: 'unknown', icon: '?', label: status || 'unknown'};
}
function Spending({data}: {data: Health}) {
 if (data.status === 'off') return <p>Shared spending limits are off. Individual run limits still apply.</p>;
 if (!data.limits) return <p role="alert">Spending status unavailable. Check the budget settings and database before starting paid work.</p>;
 const usd = (amount: number) => (amount / 1_000_000).toLocaleString('en-US', {
   style: 'currency', currency: 'USD', maximumFractionDigits: 6
 });
 return <section aria-label="Studio spending" className="spend-summary">
   <h3>Studio spending</h3>
   <p><strong>{usd(data.remaining)} available</strong> of {usd(data.limits.studio)} · {usd(data.settled)} estimated spend · {usd(data.held)} reserved</p>
   <p className="helper">Cumulative since activation. Reference rates from {data.rate_version}. Smaller limits may apply.
    {data.limits.repository !== undefined && ` Each project has a ${usd(data.limits.repository)} limit.`}
    {data.limits.epic !== undefined && ` Each epic has a ${usd(data.limits.epic)} limit.`}</p>
   {data.status==='blocked' && <p role="alert">Paid work is blocked. Check the limit, rate version and disputed usage.</p>}
   {data.pending>0 && <p className="warning">{data.pending} unsettled. Check the run timeline and provider usage before retrying. Unconfirmed requests retain their reservation.</p>}
 </section>;
}

export function SystemHealth(){
 const [data,setData]=useState<Health|null>(null),[error,setError]=useState('');
 async function refresh(){try{const response=await fetch('/v1/operations');if(!response.ok)throw new Error('System health is unavailable. Try refreshing.');setData(await response.json());setError('');}catch{setError('System health is unavailable. Try refreshing.');}}
 useEffect(()=>{void refresh();const timer=setInterval(()=>void refresh(),15000);return()=>clearInterval(timer);},[]);
 return <section className="panel" aria-label="System Health & Operations"><h2>System Health & Operations</h2><p>Read-only checks. No model calls. Refreshes every 15 seconds.{data?.checked_at&&<span> Last checked {new Date(data.checked_at).toLocaleTimeString()}.</span>}</p><button onClick={()=>void refresh()}>Refresh system health</button>{error&&<p className="error" role="alert">{error} Previously loaded checks may be out of date.</p>}{!data&&!error&&<p>Checking services…</p>}{!error && data?.spending && <Spending data={data.spending}/>}
 {error && <p>Check that Docker and the Studio services are running, then refresh.</p>}
 {data&&<><p><strong>Plan Approval: {data.policy?.plan_approval||'Human Required'} · Merge Policy: {data.policy?.merge||'Manual'}</strong></p>{data.tracing&&<p className="tracing-status">LangSmith tracing: <strong>{data.tracing.enabled?`Active (${data.tracing.mode}) · ${data.tracing.project||'default'}`:'Disabled'}</strong></p>}<p className="health-legend">Green: healthy · Amber: needs attention · Red: blocked or unavailable · Gray: unknown</p><div className="operations-grid">{[['api','API'],['database','PostgreSQL + pgvector'],['temporal','Temporal'],['live_worker','Live Worker heartbeat'],['ticket_watcher','Ticket Watcher heartbeat'],['sandbox','Sandbox availability'],['disk','Docker filesystem capacity'],['host_disk','Host disk capacity']].map(([key,title])=>{const status=healthStatus(error ? 'unknown' : data[key]?.status || 'unknown');return <article key={key} className={`health-card health-${status.tone}`}><h3>{title}</h3><p className="health-status"><span aria-hidden="true">{status.icon}</span> {status.label}</p>{key==='database'&&<p>pgvector {data.database?.pgvector||'unavailable'} · schema {data.database?.schema_version??'unknown'}</p>}{['disk','host_disk'].includes(key)&&typeof data[key]?.free_bytes==='number'&&<p>{(data[key].free_bytes/1024**3).toFixed(1)} GiB free / {(data[key].total_bytes/1024**3).toFixed(1)} GiB total</p>}{['disk','host_disk'].includes(key)&&['warning','blocked'].includes(data[key]?.status)&&<p className="helper">Free space low — run docker builder prune on the host to reclaim build cache.</p>}</article>;})}</div><Disclosure title="Diagnostics & local checks"><p>{data.disk_scope}</p><p>Run <code>uv run python scripts/doctor.py</code> on the host for Docker, Compose, physical disk and secret-permission checks.</p></Disclosure></>}</section>;
}

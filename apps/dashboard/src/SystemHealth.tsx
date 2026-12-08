import {Disclosure} from './Disclosure';
import React, {useEffect, useState} from 'react';
type Health = Record<string, any>;
function healthStatus(status: string) {
 if (status === 'ok') return {tone: 'healthy', icon: '✓', label: 'Healthy'};
 if (['blocked', 'unhealthy', 'unavailable', 'failed'].includes(status)) return {tone: 'critical', icon: '×', label: status};
 if (['warning', 'degraded', 'stale'].includes(status)) return {tone: 'caution', icon: '!', label: status};
 return {tone: 'unknown', icon: '?', label: status || 'unknown'};
}
export function SystemHealth(){
 const [data,setData]=useState<Health|null>(null),[error,setError]=useState('');
 async function refresh(){try{const response=await fetch('/v1/operations');if(!response.ok)throw new Error('System health is unavailable. Try refreshing.');setData(await response.json());setError('');}catch{setError('System health is unavailable. Try refreshing.');}}
 useEffect(()=>{void refresh();const timer=setInterval(()=>void refresh(),15000);return()=>clearInterval(timer);},[]);
 return <section className="panel" aria-label="System Health & Operations"><h2>System Health & Operations</h2><p>Read-only checks. No model calls. Refreshes every 15 seconds.</p><button onClick={()=>void refresh()}>Refresh system health</button>{error&&<p className="error" role="alert">{error} Previously loaded checks may be out of date.</p>}{!data&&!error&&<p>Checking services…</p>}{data&&<><p><strong>Plan Approval: Human Required · Merge Policy: Manual</strong></p>{data.tracing&&<p className="tracing-status">LangSmith tracing: <strong>{data.tracing.enabled?`Active (${data.tracing.mode}) · ${data.tracing.project||'default'}`:'Disabled'}</strong></p>}<p className="health-legend">Green: healthy · Amber: needs attention · Red: blocked or unavailable · Gray: unknown</p><div className="operations-grid">{[['api','API'],['database','PostgreSQL + pgvector'],['temporal','Temporal'],['live_worker','Live Worker heartbeat'],['ticket_watcher','Ticket Watcher heartbeat'],['sandbox','Sandbox availability'],['disk','Docker filesystem capacity'],['host_disk','Host disk capacity']].map(([key,title])=>{const status=healthStatus(error ? 'unknown' : data[key]?.status || 'unknown');return <article key={key} className={`health-card health-${status.tone}`}><h3>{title}</h3><p className="health-status"><span aria-hidden="true">{status.icon}</span> {status.label}</p>{key==='database'&&<p>pgvector {data.database?.pgvector||'unavailable'} · schema {data.database?.schema_version??'unknown'}</p>}{['disk','host_disk'].includes(key)&&typeof data[key]?.free_bytes==='number'&&<p>{(data[key].free_bytes/1024**3).toFixed(1)} GiB free / {(data[key].total_bytes/1024**3).toFixed(1)} GiB total</p>}</article>;})}</div><Disclosure title="Diagnostics & local checks"><p>{data.disk_scope}</p><p>Run <code>uv run python scripts/doctor.py</code> on the host for Docker, Compose, physical disk and secret-permission checks.</p></Disclosure></>}</section>;
}

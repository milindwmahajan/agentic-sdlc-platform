import {useDiskBlocked, selectedRepository} from './repository';
import {Select} from "./Select";
import React, {useEffect,useState} from 'react';

type Ticket={external_id:string;key:string;title:string;body:string;labels:string[];content_digest:string;acceptance_criteria:string[];readiness:{ready:boolean;status:string;reasons:string[]};existing_run?:{id:string;status:string}|null};
async function request(path:string,body?:unknown){
 const r=await fetch('/v1/tickets'+path,{method:body?'POST':'GET',headers:body?{'Content-Type':'application/json','X-SDLC-Client':'local-demo'}:{},body:body?JSON.stringify(body):undefined});
 const data=await r.json();if(!r.ok)throw Error(typeof data.detail==='string'?data.detail:'Check submitted settings');return data;
}
export function TicketIntake({onStarted,onOpenRun}:{onStarted:(id:string)=>void;onOpenRun?:(id:string)=>void}){
 const diskBlocked=useDiskBlocked();
 const [config,setConfig]=useState<any>(null),[mode,setMode]=useState('manual_only'),[label,setLabel]=useState('ready-for-ai'),[interval,setIntervalValue]=useState(60);
 const [issues,setIssues]=useState<Ticket[]|null>(null),[issueQuery,setIssueQuery]=useState(''),[selected,setSelected]=useState<Ticket|null>(null),[message,setMessage]=useState(''),[error,setError]=useState(''),[busy,setBusy]=useState(false),[ack,setAck]=useState(false),[intakes,setIntakes]=useState<any[]>([]),[startedRunId,setStartedRunId]=useState<string|null>(null);
 const [deliveries,setDeliveries]=useState<{provider:string;key:string|null;event:string;received_at:string;outcome:string;detail:string}[]>([]);
 async function load(){setError('');try{const c=await request('/config');setConfig(c);setMode(c.mode||'manual_only');setLabel(c.trigger_label||'ready-for-ai');setIntervalValue(c.poll_interval||60);const ints=await request('/intakes');setIntakes(Array.isArray(ints)?ints:[]);if(c.webhook_route){const rows=await request('/deliveries');setDeliveries(Array.isArray(rows)?rows:[]);}}catch(e){setError((e as Error).message);}}
 useEffect(()=>{void load();},[]);
 async function browse(){setBusy(true);setError('');setSelected(null);try{setIssues((await request('/github/issues')).issues);}catch(e){setError((e as Error).message);setIssues(null);}finally{setBusy(false);}}
 async function save(){setBusy(true);setError('');setStartedRunId(null);try{const c=await request('/config',{mode,trigger_label:label,poll_interval:interval,expected_revision:config.revision});setConfig({...config,...c});setAck(false);setMessage('Intake configuration saved. Human plan approval and manual merge remain required.');}catch(e){setError((e as Error).message);}finally{setBusy(false);}}
 async function start(){if(!selected)return;setBusy(true);setError('');try{const r=await request('/github/start',{number:Number(selected.external_id),content_digest:selected.content_digest});if(!r.id)throw Error(r.readiness?.reasons?.join('. ')||'Ticket cannot start');setStartedRunId(r.id);setMessage(`Planning request ${r.outcome.replaceAll('_',' ')}. Waiting for a repository slot; implementation requires plan approval.`);setIntakes(await request('/intakes'));onStarted(r.id);}catch(e){setError((e as Error).message);}finally{setBusy(false);}}
 const visibleIssues=issues===null?null:issues.filter(t=>!issueQuery.trim()||`${t.key} ${t.title} ${t.labels.join(' ')}`.toLowerCase().includes(issueQuery.trim().toLowerCase()));
 return <section className="panel ticket-intake" aria-label="Ticket intake">
 <h2>Ticket intake</h2><p>Browse and validate GitHub issues without model charges. Starting planning uses your saved model configuration; merging remains manual.</p>
 {config&&<p className="board-status">Intake: {config.mode==='auto_plan_on_ready_label'?`Auto-plan (${config.trigger_label})`:'Manual only'} · Watcher: {config.watcher?.healthy?'healthy':'unavailable'}</p>}
 {error&&<p className="error" role="alert">{error}</p>}{message&&<div className="notice status-banner" role="status"><span>{message}</span>{startedRunId&&onOpenRun&&<button type="button" onClick={()=>onOpenRun(startedRunId)}>Open workflow run →</button>}</div>}
 <div className="ticket-intake-grid"><div className="ticket-intake-main">
 <div className="actions"><button className="primary" disabled={busy} onClick={browse}>Browse Open Issues</button><button disabled={busy} onClick={load}>Refresh intake status</button></div>
 {config?.webhook_route&&<section aria-label="External ticket connections"><h3>Jira and Linear intake</h3>
 <p>Webhook destination: <strong>{config.webhook_route.repository||'Unconfigured'}</strong></p>
 {selectedRepository()!==config.webhook_route.repository?<p role="status" className="warning">The active repository differs from the webhook destination. Select the destination to review its trigger policy, or update deployment routing.</p>:<p>Trigger policy: {config.mode==='manual_only'?'Manual only':config.trigger_label}</p>}
 <p>Jira project: {config.webhook_route.jira_project||'Missing'} · Signing secret: {config.webhooks_configured?.jira?'Set':'Missing'} · Site URL: {config.webhook_route.jira_url_configured?'Set':'Missing'}</p>
 <p>Linear team: {config.webhook_route.linear_team||'Missing'} · Signing secret: {config.webhooks_configured?.linear?'Set':'Missing'}</p>
 <p>Create issues in your tracker. Studio tracks engineering progress on its Delivery Board. External board transitions and epic membership are managed separately.</p>
 <h4>Recent signed deliveries · {selectedRepository()}</h4>
 {deliveries.length===0?<p>No recorded deliveries for this repository since diagnostics were enabled.</p>:<ul>{deliveries.map((d,i)=><li key={i}><strong>{d.provider} · {d.key||d.event}</strong> · {new Date(d.received_at).toLocaleString()} · {d.outcome.replaceAll('_',' ')}<p>{d.detail||({queued:'Follow the run in Recent ticket intake.',duplicate_ticket:'This ticket revision already has an intake.',ignored_event_or_scope:'Check the configured project or team and event subscription.',stale_event:'A newer ticket update has already been received.'} as Record<string,string>)[d.outcome]}</p></li>)}</ul>}
 </section>}
 {issues!==null&&<div aria-label="Open GitHub issues">
  {issues.length>0&&<input type="search" aria-label="Filter open GitHub issues" placeholder="Filter issues by title or label…" value={issueQuery} onChange={e=>setIssueQuery(e.target.value)}/>}
  {issues.length===0?<p>No open GitHub issues. Create an issue using the template below, then refresh.</p>:visibleIssues&&visibleIssues.length===0?<p className="helper">No open issues match “{issueQuery}”.</p>:(visibleIssues||[]).map(t=><article key={t.external_id} data-tone={t.readiness.ready?'mint':'warm'} className="ticket-card"><strong>{t.key} · {t.title}</strong><p>{t.labels.join(', ')||'No labels'} · <b>{t.readiness.status}</b></p>{t.existing_run&&<div className="actions"><p>Existing run: {t.existing_run.status.replaceAll('_',' ')}</p>{onOpenRun&&<button type="button" onClick={()=>onOpenRun(t.existing_run!.id)}>Open run →</button>}</div>}<button disabled={busy} onClick={()=>setSelected(t)}>Select {t.key}</button></article>)}
 </div>}
 {selected&&<div data-tone={selected.readiness.ready?'mint':'warm'} className="ticket-card" aria-label="Selected ticket"><h3>{selected.key} · {selected.title}</h3><p>{selected.readiness.status}</p><ul>{selected.readiness.reasons.map(r=><li key={r}>{r}</li>)}</ul><pre>{selected.body}</pre><button className="primary" disabled={diskBlocked||busy||!selected.readiness.ready||!!selected.existing_run} onClick={start}>Start planning for selected ticket</button><p>Ticket content is rechecked before starting. Repeated requests reuse the same ticket-version run.</p></div>}
 {intakes.length>0&&<section aria-label="Recent ticket intake"><h3>Recent ticket intake</h3><div className="analytics-table"><table><thead><tr><th>Ticket</th><th>Title</th><th>Status</th><th>Detail</th><th>Run</th></tr></thead><tbody>{intakes.map(r=><tr key={r.id}><th>{r.ticket.key}</th><td>{r.ticket.title}</td><td>{r.status.replaceAll('_',' ')}</td><td>{r.reason||'—'}</td><td>{r.run_id&&onOpenRun?<button type="button" onClick={()=>onOpenRun(r.run_id)}>Open run →</button>:'—'}</td></tr>)}</tbody></table></div></section>}
 </div>
 {config&&<section className="intake-config-card" aria-label="Automatic intake configuration">
 <details><summary>Ticket Readiness helper and template</summary><p>Use a clear title, a Requirement section, and an explicit Acceptance Criteria list. Out of Scope and Constraints are optional. Readiness checks structure, not business correctness.</p><textarea aria-label="Markdown ticket template" readOnly rows={14} value={config.template}/><button onClick={async()=>{try{await navigator.clipboard.writeText(config.template);setMessage('Ticket template copied. Replace example content before creating your issue.');}catch{setError('Copy unavailable; select and copy the template text.');}}}>Copy Markdown template</button></details>
 <h3>Ticket Intake Configuration</h3><label>Intake mode<Select aria-label="Intake mode" value={mode} onChange={e=>{setMode(e.target.value);setAck(false);}}><option value="manual_only">Manual only</option><option value="auto_plan_on_ready_label">Plan automatically for ready labeled tickets</option></Select></label>
 <label>Trigger label<input value={label} maxLength={80} onChange={e=>setLabel(e.target.value)}/></label><label>Poll interval (seconds)<input type="number" min={30} max={3600} value={interval} onChange={e=>setIntervalValue(Number(e.target.value))}/></label>
 <p>Polling works locally without a tunnel. Webhook delivery requires a reachable endpoint and a configured signing secret. Creating an unlabeled ticket never starts planning.</p>
 {mode==='auto_plan_on_ready_label'&&<label><input type="checkbox" checked={ack} onChange={e=>setAck(e.target.checked)}/>I authorize paid planning for open, ready tickets carrying this label, including existing labeled tickets. Implementation still waits for human approval.</label>}
 <button disabled={busy||!label.trim()||interval<30||interval>3600||(mode==='auto_plan_on_ready_label'&&!ack)} onClick={save}>Save intake configuration</button>
 <p>Watcher: {config.watcher?.message} {config.watcher?.healthy?'':'(heartbeat unavailable)'}</p>
 </section>}</div>
 </section>;
}

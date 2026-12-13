import {ExternalTicket,externalKey} from './ExternalTicket';
import {TicketBadges, type Delivery} from './TicketBadges';
import {PRSummary, type LocalVerification} from './PRSummary';
import {RunRetry} from './RunRetry';
import React, {useEffect, useRef, useState} from 'react';
import {PlanReview} from './PlanReview';
import {Select} from './Select';
import {useDiskBlocked, selectedRepository,defaultRepository,paidHandoffText,type PlanApprovalMode} from './repository';

type Event = {sequence:number;state:string;message:string;timestamp:string};
type BoardRun = {local_verification?:LocalVerification;id:string;title:string;state:string;mode?:string;repository?:string;backlog_item_id?:string;approved_revision?:number;recovery_run_id?:string;revision:number;generation:number;plan:string[]|null;plan_digest:string|null;candidate:string|null;base?:string;questions?:string[];ticket?:{provider?:string;key?:string;url?:string}|null;cycle:number;events:Event[];pr?:{number:number;url:string;candidate?:string}|null;pr_lifecycle?:{merged_at?:string;state?:string;head?:string;base?:string;external_head?:boolean};merge_policy?:{mode:'manual'|'automatic';revision:number};evidence?:{kind:string;status:string;tests:number|null;findings?:string[];advisories?:string[]}[]};
type Ticket = {plan_approval_mode?:PlanApprovalMode|null;delivery?:Delivery;id:string;state:string;revision:number;repository?:string;run_id?:string;updated_at?:string;approved_revision?:number;readiness?:{ready:boolean};draft:{title:string;requirement?:string;acceptance_criteria?:string[]};issue?:{url:string;number:number};history?:{revision:number;run_id?:string}[]};
const columns = [ ['backlog','Backlog'], ['ready','Ready'], ['planning','Planning'], ['approval','Awaiting Approval'], ['development','Development'], ['verification','Verification & Review'], ['pr','PR Ready'], ['done','Done · Merged'], ['demo','Demo Complete'], ['closed','Stopped / Closed'] ];
const stages:Record<string,string> = {
 awaiting_review_retry:'approval',planning:'planning',discussing_plan:'approval',awaiting_plan_approval:'approval',queued:'development',implementing:'development',repairing:'development',testing:'verification',verifying:'verification',publishing:'verification',ready_for_review:'verification',
 pr_opened:'pr',pr_open_clean:'pr',pr_behind_base:'pr',pr_conflicted:'pr',pr_status_pending:'pr',awaiting_checks:'pr',merging:'pr',merge_unconfirmed:'pr',pr_merged:'done',merged:'done',reviewed:'demo',cancelled:'closed',cancelling:'closed',expired:'closed',pr_closed_unmerged:'closed',
};
const human = (s:string)=>s.replaceAll('_',' ');
function stage(run:BoardRun) {
 if(run.state==='needs_attention') {
  const previous=[...run.events].reverse().find(e=>!!stages[e.state]);
  return previous ? stages[previous.state] : 'closed';
 }
 // A simulation can never claim an actual merge.
 if(run.mode!=='live' && ['merged','pr_merged'].includes(run.state)) return 'demo';
 return stages[run.state] || 'closed';
}
function ticketTone(state:string) {
 if(['archived','rejected'].includes(state)) return 'muted';
 if(['approved','published'].includes(state)) return 'mint';
 if(state==='ready_for_approval') return 'amber';
 if(state==='sent_to_sdlc') return 'sky';
 return 'warm';
}
function runTone(run:BoardRun,attention:boolean) {
 if(attention) return 'blush';
 const s=stage(run);
 if(s==='done') return 'mint';
 if(s==='pr') return 'lavender';
 if(s==='approval') return 'amber';
 if(s==='closed') return 'muted';
 if(s==='demo') return 'warm';
 return 'sky';
}
function nextAction(run:BoardRun) {
 if(run.state==='awaiting_review_retry') return 'Open the run to authorize a paid retry of inconclusive reviews or cancel';
 if(run.state==='awaiting_plan_approval') return 'Your action: discuss and approve the plan';
 if(['needs_attention','pr_conflicted','pr_behind_base','merge_unconfirmed'].includes(run.state)) return 'Your action: inspect the blocker and recovery options';
 if(run.state==='ready_for_review') return 'Your action: review the simulation evidence';
 if(stage(run)==='pr') return 'Your action: check PR status and GitHub review';
 if(stage(run)==='done') return 'GitHub merge confirmed · deployment not verified';
 if(stage(run)==='demo') return 'Simulation finished · no repository changes';
 if(stage(run)==='closed') return 'Inspect history before starting another attempt';
 return 'Agents working · no action required';
}
function elapsed(timestamp?:string) {
 const milliseconds=timestamp ? Date.now()-Date.parse(timestamp) : NaN;
 if(!Number.isFinite(milliseconds)) return 'Time unavailable';
 const seconds=Math.max(0,Math.floor(milliseconds/1000));
 return seconds<60 ? `${seconds}s` : seconds<3600 ? `${Math.floor(seconds/60)}m` : `${Math.floor(seconds/3600)}h ${Math.floor(seconds%3600/60)}m`;
}
type PendingEpic = {id:string;title:string;state:string;revision:number;repository?:string;ticket_count?:number;question_count?:number;};
export function DeliveryBoard({runs:initialRuns,online,connecting=false,onOpenRun,onBacklog,onEpics,onSimulation}:{runs:BoardRun[];online:boolean;connecting?:boolean;onOpenRun:(id:string)=>void;onBacklog:(id:string)=>void;onEpics?:(id?:string)=>void;onSimulation:()=>void}) {
 const diskBlocked=useDiskBlocked();
 const [runs,setRuns]=useState<BoardRun[]>([]);
 const [scope,setScope]=useState('active'),[hideStopped,setHideStopped]=useState(true),[ticketId,setTicketId]=useState<string|null>(null);
 const [busy,setBusy]=useState(false),[actionError,setActionError]=useState(''),[truncated,setTruncated]=useState(false),[paid,setPaid]=useState<string|null>(null);
 const [planApprovalMode,setPlanApprovalMode]=useState<PlanApprovalMode>('manual');
 const pending=useRef<{payload:string;key:string}|null>(null);
 const [tickets,setTickets]=useState<Ticket[]>([]),[pendingEpics,setPendingEpics]=useState<PendingEpic[]>([]),[ticketError,setTicketError]=useState(''),[loaded,setLoaded]=useState(false);
 const [filter,setFilter]=useState('live'),[search,setSearch]=useState(''),[selected,setSelected]=useState<string|null>(null);
 const [announcement,setAnnouncement]=useState(''),[changed,setChanged]=useState<string[]>([]);
 const previous=useRef<Map<string,string>|null>(null);
 const viewport=useRef<HTMLDivElement>(null);
 const [follow,setFollow]=useState(true),[hideEmpty,setHideEmpty]=useState(false);
 const COMPLETED_LIMIT=4;
 const [expandedCols,setExpandedCols]=useState<Record<string,boolean>>({});
 const [expandColumns,setExpandColumns]=useState<boolean>(()=>{try{return localStorage.getItem('sdlc-board-expand')==='true';}catch{return false;}});
 const [compact,setCompact]=useState<boolean>(()=>{try{return localStorage.getItem('sdlc-board-compact')==='true';}catch{return false;}});
 const [scrollEdges,setScrollEdges]=useState({start:true,end:false});
 const history=useRef<HTMLElement>(null);
 function updateEdges(){const el=viewport.current;if(el)setScrollEdges({start:el.scrollLeft<2,end:el.scrollLeft+el.clientWidth>=el.scrollWidth-2});}
 function scrollBoard(direction:number){const el=viewport.current;if(el)el.scrollBy({left:direction*el.clientWidth*.85,behavior:window.matchMedia('(prefers-reduced-motion: reduce)').matches?'instant':'smooth'});}
 function jump(id:string){const el=viewport.current,column=el?.querySelector<HTMLElement>(`.board-column-${id}`);if(el&&column)el.scrollTo({left:el.scrollLeft+column.getBoundingClientRect().left-el.getBoundingClientRect().left,behavior:'smooth'});}
 function closeHistory(){const id=selected;setSelected(null);setTicketId(null);setActionError('');requestAnimationFrame(()=>{if(id)viewport.current?.querySelector<HTMLButtonElement>(`[data-run-id="${CSS.escape(id)}"]`)?.focus({preventScroll:true});});}
 useEffect(()=>{const el=viewport.current;if(!el)return;const observer=new ResizeObserver(updateEdges);observer.observe(el);updateEdges();return()=>observer.disconnect();},[]);
 useEffect(()=>{if(!selected&&!ticketId)return;const key=(e:KeyboardEvent)=>{if(e.key==='Escape')closeHistory();};window.addEventListener('keydown',key);if(window.innerWidth<1000)history.current?.scrollIntoView({block:'start',behavior:'smooth'});return()=>window.removeEventListener('keydown',key);},[selected,ticketId]);
 useEffect(()=>{try{localStorage.setItem('sdlc-board-expand',expandColumns?'true':'false');}catch{/* Storage optional. */}},[expandColumns]);
 useEffect(()=>{try{localStorage.setItem('sdlc-board-compact',compact?'true':'false');}catch{/* Storage optional. */}},[compact]);
 useEffect(()=>{requestAnimationFrame(updateEdges);},[filter,hideEmpty,search,runs,tickets,selected]);
 const followed=runs.find(r=>r.id===selected);
 const followedStage=followed?stage(followed):null;
 useEffect(()=>{if(!follow||!selected||!viewport.current)return;const card=viewport.current.querySelector<HTMLElement>(`[data-run-id="${CSS.escape(selected)}"]`);if(card){const board=viewport.current;board.scrollTo({left:board.scrollLeft+card.getBoundingClientRect().left-board.getBoundingClientRect().left-14,behavior:window.matchMedia('(prefers-reduced-motion: reduce)').matches?'instant':'smooth'});}},[selected,followedStage,follow,filter]);
 useEffect(()=>{
  let cancelled=false;let timer:ReturnType<typeof setTimeout>;
  async function poll(){try{const response=await fetch(`/v1/board?scope=${scope}`);if(!response.ok)throw Error();const data=await response.json();if(!Array.isArray(data.items)||!Array.isArray(data.runs))throw Error();if(!cancelled){setTickets(data.items);setRuns(data.runs);setPendingEpics(Array.isArray(data.epics)?data.epics:[]);setPlanApprovalMode(data.plan_approval_mode||'manual');setTruncated(!!data.truncated);setTicketError('');setLoaded(true);}}catch{if(!cancelled)setTicketError('Board unavailable. Previously loaded data may be stale; actions are disabled.');}finally{if(!cancelled)timer=setTimeout(poll,2000);}}
  setRuns([]);setTickets([]);setPendingEpics([]);setSelected(null);setTicketId(null);setLoaded(false);void poll();return()=>{cancelled=true;clearTimeout(timer);};
 },[scope]);
 useEffect(()=>{
  const current=new Map(runs.map(r=>[r.id,`${r.state}:${r.events.at(-1)?.sequence}`]));
  if(previous.current){const moved=runs.filter(r=>previous.current!.get(r.id)!==current.get(r.id));if(moved.length){setChanged(moved.map(r=>r.id));setAnnouncement(moved.slice(0,3).map(r=>`${r.title}: ${human(r.state)}`).join('. '));}}
  previous.current=current;
 },[runs]);
 useEffect(()=>{if(!changed.length)return;const timer=setTimeout(()=>setChanged([]),4000);return()=>clearTimeout(timer);},[changed]);
 const matching=(title:string)=>title.toLowerCase().includes(search.toLowerCase());
 const scoped=runs.filter(r=>scope==='all'||(r.repository||defaultRepository)===selectedRepository());
 const filtered=scoped.filter(r=>(filter==='all'||(filter==='live'?r.mode==='live':r.mode!=='live'))&&matching(r.title+' '+externalKey(r.ticket)));
 const historical=(r:BoardRun)=>['needs_attention','cancelled','expired'].includes(r.state)&&(!!r.recovery_run_id||Date.now()-Date.parse(r.events.at(-1)?.timestamp||'')>86400000||scoped.some(n=>n.id!==r.id&&!!r.backlog_item_id&&n.backlog_item_id===r.backlog_item_id&&(n.approved_revision??0)>=(r.approved_revision??0)&&Date.parse(n.events[0]?.timestamp)>Date.parse(r.events[0]?.timestamp)));
 const hiddenCount=hideStopped?filtered.filter(historical).length:0;
 const visibleRuns=filtered.filter(r=>!hideStopped||!historical(r));
 const visibleTickets=filter==='simulation'?[]:tickets.filter(t=>(scope==='all'||(t.repository||defaultRepository)===selectedRepository())&&matching(t.draft.title)&&!runs.some(r=>r.id===t.run_id||(r.backlog_item_id===t.id&&r.approved_revision===t.revision)||(t.state==='published'&&!!t.issue?.url&&r.mode==='live'&&r.ticket?.url===t.issue.url)));
 const visiblePendingEpics=filter==='simulation'?[]:pendingEpics.filter(e=>(scope==='all'||(e.repository||defaultRepository)===selectedRepository())&&matching(e.title));
 const groups=columns.filter(([id])=>filter==='simulation'?!['backlog','ready','done','pr'].includes(id):filter==='live'?id!=='demo':true).map(([id,title])=>({id,title,columnRuns:visibleRuns.filter(r=>stage(r)===id),columnTickets:visibleTickets.filter(t=>(['archived','rejected'].includes(t.state)?'closed':['approved','published','sent_to_sdlc'].includes(t.state)?'ready':'backlog')===id)}));
 const displayed=groups.filter(g=>!hideEmpty||g.columnRuns.length+g.columnTickets.length>0);
 const detail=runs.find(r=>r.id===selected);
 const ticketDetail=tickets.find(t=>t.id===ticketId);
 const ticketPlanMode=ticketDetail?.plan_approval_mode ?? (scope==='active' ? planApprovalMode : null);
 const handoffKey=ticketDetail&&ticketPlanMode ? [ticketDetail.id,ticketDetail.revision,ticketDetail.approved_revision,ticketPlanMode].join(':') : null;
 async function act(action:string,extra:Record<string,unknown>={}){
  if(!detail||busy||ticketError||!online)return false;
  const body={action,expected_revision:detail.revision,...extra};const payload=JSON.stringify({id:detail.id,...body});const key=pending.current?.payload===payload?pending.current.key:crypto.randomUUID();pending.current={payload,key};setBusy(true);setActionError('');
  try{const response=await fetch(`/v1/runs/${encodeURIComponent(detail.id)}/commands`,{method:'POST',headers:{'Content-Type':'application/json','X-SDLC-Client':'local-demo','x-sdlc-repository':detail.repository||defaultRepository},body:JSON.stringify({...body,command_id:key})});const result=await response.json();if(!response.ok)throw Error(typeof result.detail==='string'?result.detail:'Approval was rejected; refresh and review the latest version.');pending.current=null;const refreshed=await fetch(`/v1/runs/${encodeURIComponent(detail.id)}`,{headers:{'x-sdlc-repository':detail.repository||defaultRepository}});if(refreshed.ok){const fresh=await refreshed.json();setRuns(old=>old.map(r=>r.id===fresh.id?fresh:r));}return true;}catch(e){setActionError((e as Error).message);return false;}finally{setBusy(false);}
 }
 async function handoff(){if(!ticketDetail||!handoffKey||paid!==handoffKey||busy||ticketError||!online)return;setBusy(true);setActionError('');try{const r=await fetch(`/v1/backlog/${ticketDetail.id}/handoff`,{method:'POST',headers:{'Content-Type':'application/json','X-SDLC-Client':'local-demo','x-sdlc-repository':ticketDetail.repository||defaultRepository},body:JSON.stringify({approved_revision:ticketDetail.revision,expected_plan_approval_mode:ticketPlanMode})});const result=await r.json();if(!r.ok)throw Error(typeof result.detail==='string'?result.detail:'Ticket changed; refresh and review.');setTicketId(null);setPaid(null);setSelected(result.id);setAnnouncement('Intake queued. Plan approval follows the confirmed policy.');}catch(e){setActionError((e as Error).message);}finally{setBusy(false);}}

 return <section aria-label="Delivery Board" className="delivery-workspace">
  <div className="panel board-toolbar">
   <div className="board-tools"><label>Show work<Select aria-label="Board mode" value={filter} onChange={e=>setFilter(e.target.value)}><option value="live">Live delivery & backlog</option><option value="simulation">Simulations · no paid calls</option><option value="all">All work · labelled by mode</option></Select></label><label>Repository<Select aria-label="Board repository" value={scope} onChange={e=>setScope(e.target.value)}><option value="active">Active repository</option><option value="all">All repositories</option></Select></label><label>Find a ticket<input type="search" aria-label="Search board" value={search} onChange={e=>setSearch(e.target.value)} placeholder="Search ticket titles…"/></label></div>
   <div className="board-meta-row">
    <p className="board-status" role="status">{connecting?'Connecting to services…':!online?'Updates disconnected · displayed run data may be stale':filter==='simulation'?'SIMULATION VIEW · Fixture activity only. No paid models or GitHub changes.':filter==='all'?'MIXED VIEW · Live and simulated work are labelled separately':scope==='all'?'LIVE DELIVERY · Plan approval varies by repository · Manual merge':planApprovalMode==='auto_when_clear'?'LIVE DELIVERY · Auto-approve clear plans · Manual merge':'LIVE DELIVERY · Human plan approval · Manual merge'}</p>
    <p>{scope==='active'?selectedRepository():'All repositories'} · Showing active &amp; completed · {hiddenCount} historical stopped attempts hidden</p>
   </div>
   {ticketError&&<p className="error" role="alert">{ticketError}</p>}
   {!loaded&&!ticketError&&filter!=='simulation'&&<p>Loading backlog…</p>}
   {truncated&&<p className="warning">Showing the latest 1,000 snapshots. Older history is not included.</p>}<div className="board-options"><label><input type="checkbox" checked={hideStopped} onChange={e=>setHideStopped(e.target.checked)}/>Hide superseded / older stopped attempts</label><label><input type="checkbox" checked={hideEmpty} onChange={e=>setHideEmpty(e.target.checked)}/>Hide empty stages</label><label><input type="checkbox" checked={follow} onChange={e=>setFollow(e.target.checked)}/>Follow the selected run as it moves across columns</label><label><input type="checkbox" checked={compact} onChange={e=>setCompact(e.target.checked)}/>Compact cards</label><label><input type="checkbox" checked={expandColumns} onChange={e=>setExpandColumns(e.target.checked)}/>Expand all columns (full board view)</label><details><summary>How this board works</summary><p>One card per run attempt. States and backlog refresh about every 2 seconds. Click a card for full activity and history. Approved tickets awaiting intake stay in Ready. Human approvals cannot be bypassed.</p></details></div>
   <span className="sr-only" aria-live="polite">{announcement}</span>
  </div>
  {visiblePendingEpics.length>0&&<section className="panel pending-epics-callout" aria-label="Pending epics"><div className="pending-epics-header"><div><strong>{visiblePendingEpics.length} pending epic{visiblePendingEpics.length===1?'':'s'} awaiting breakdown approval or ticket creation</strong><p className="helper">Epics stay in Epics &amp; Queue until their breakdown is approved and tickets are created.</p></div></div><div className="pending-epic-list">{visiblePendingEpics.map(e=><div className="pending-epic-row" key={e.id}><div><strong>{e.title}</strong><span>{human(e.state)} · v{e.revision} · {e.ticket_count??0} drafted stories{e.question_count?` · ${e.question_count} open questions`:''}</span></div><button type="button" className="primary" onClick={()=>onEpics?.(e.id)}>Open in Epics →</button></div>)}</div></section>}
  <nav className="board-stage-nav" aria-label="Jump to delivery stage">{displayed.map(g=>{const total=g.columnRuns.length+g.columnTickets.length;return <button key={g.id} className={total>0?'has-items':undefined} onClick={()=>jump(g.id)}>{g.title} <span>{total}</span></button>;})}</nav>
  <div className="board-scroll-controls"><span>Scroll across stages · scroll inside a column for more tickets</span><div><button aria-label="Previous stages" disabled={scrollEdges.start} onClick={()=>scrollBoard(-1)}>←</button><button aria-label="Next stages" disabled={scrollEdges.end} onClick={()=>scrollBoard(1)}>→</button></div></div>
  <div className={`board-layout ${detail||ticketDetail?'with-history':''}`}>
  <div ref={viewport} onScroll={updateEdges} className={`delivery-board${expandColumns?' board-expanded':''}${compact?' board-compact':''}`} tabIndex={0} aria-label="Delivery stages — scroll horizontally">
   {!displayed.length&&<p className="board-empty">No matching items. Clear the search or show empty stages.</p>}
   {displayed.map(({id,title,columnRuns,columnTickets})=>{
    const totalCount=columnRuns.length+columnTickets.length;
    const canCap=['done','demo','closed'].includes(id)&&totalCount>COMPLETED_LIMIT;
    const isExpanded=!!expandedCols[id];
    const shownRuns=canCap&&!isExpanded?columnRuns.slice(0,COMPLETED_LIMIT):columnRuns;
    const shownTickets=canCap&&!isExpanded?columnTickets.slice(0,Math.max(0,COMPLETED_LIMIT-shownRuns.length)):columnTickets;
    return <section className={`board-column board-column-${id}`} aria-label={title} key={id}><h3>{title} <span>{totalCount}</span></h3><div className="board-column-cards" tabIndex={0} aria-label={`${title} tickets`}>
     {!totalCount&&<p className="board-empty">{id==='backlog'&&visiblePendingEpics.length>0?`${visiblePendingEpics.length} pending epic${visiblePendingEpics.length===1?'':'s'} above — approve and create tickets in Epics & Queue to populate Backlog.`:'No items'}</p>}
     {shownTickets.map(t=><button className="board-card" data-tone={ticketTone(t.state)} key={t.id} onClick={()=>{setTicketId(t.id);setSelected(null);setPaid(null);setActionError('');}}><span className="board-mode">TICKET · v{t.revision}</span><strong>{t.draft.title}</strong><TicketBadges delivery={t.delivery}/><span>{human(t.state)}</span><small>{t.repository||selectedRepository()}</small><span className="board-next">{t.state==='sent_to_sdlc'?'Intake queued · waiting for run snapshot':'Open Backlog to review this ticket'}</span></button>)}
     {shownRuns.map(r=>{const attention=['needs_attention','pr_conflicted','pr_behind_base','merge_unconfirmed'].includes(r.state);const doneCard=stage(r)==='done';const mergedAt=r.pr_lifecycle?.merged_at || [...r.events].reverse().find(e=>['merged','pr_merged'].includes(e.state))?.timestamp;const repairs=Math.max(r.cycle || 0,r.events.filter(e=>e.state==='repairing').length);return <button key={r.id} data-run-id={r.id} data-tone={runTone(r,attention)} className={`board-card ${attention?'board-blocked':''} ${changed.includes(r.id)?'board-changed':''}`} aria-pressed={selected===r.id} onClick={()=>{setSelected(r.id);setTicketId(null);setActionError('');}}><span className="board-mode">{r.mode==='live'?'LIVE':'SIMULATION'} · {r.id.slice(-8)}{r.pr?.number?` · PR #${r.pr.number}`:''}</span><strong>{r.title}</strong>{externalKey(r.ticket)&&<small>{externalKey(r.ticket)}</small>}{doneCard?<div className="board-done-meta"><span className="board-state board-state-done">Merged</span><small>{mergedAt ? `${elapsed(mergedAt)} ago` : 'Merge time unavailable'}{!online?' (stale)':''}</small></div>:<><span className={`board-state ${attention?'board-attention':''}`}>{attention?'! ':''}{r.state==='needs_attention'?'Needs attention':`${attention?'Needs attention · ':''}${human(r.state)}`}</span><p>{r.events.at(-1)?.message||'Waiting for the next recorded event.'}</p>{r.backlog_item_id&&<small>Ticket {r.backlog_item_id.slice(-8)} · approved v{r.approved_revision??'unknown'}</small>}<small>{repairs>0?`Repair attempt ${repairs} · `:''}{elapsed(r.events.at(-1)?.timestamp)} since last event{!online?' (stale)':''}</small></>}</button>;})}
     {canCap&&<button type="button" className="board-col-more" onClick={()=>setExpandedCols(old=>({...old,[id]:!old[id]}))}>{isExpanded?`Show latest ${COMPLETED_LIMIT}`:`Show all ${totalCount} (+${totalCount-COMPLETED_LIMIT} older)`}</button>}
    </div></section>;
   })}
  </div>
  {detail&&<section ref={history} className="panel board-history" aria-label="Ticket transition history"><div className="section-title"><h2>{detail.title}</h2><ExternalTicket ticket={detail.ticket}/><button onClick={closeHistory}>Close history</button></div><p>{detail.mode==='live'?'LIVE':'SIMULATION'} · {human(detail.state)} · {detail.id}</p><button className="primary" onClick={()=>onOpenRun(detail.id)}>Open run, approvals & evidence</button>{detail.pr&&<PRSummary run={detail}/>}<RunRetry key={detail.id} run={detail} online={online&&!ticketError} busy={busy} onOpenRun={onOpenRun}/>{actionError&&<p className="error" role="alert">{actionError}</p>}{detail.state==='awaiting_plan_approval'&&<PlanReview key={`${detail.id}:${detail.plan_digest}`} run={detail} busy={busy} online={online&&!ticketError} act={act}/>} {detail.state==='ready_for_review'&&detail.mode!=='live'&&<><p>Fixture evidence only. No PR or merge is performed.</p><button disabled={busy||!online||!!ticketError} onClick={()=>void act('accept_review',{candidate:detail.candidate})}>Acknowledge simulated review</button></>}<p className="board-next">{nextAction(detail)}</p><p>{detail.mode==='live'?detail.repository||selectedRepository():'Simulation · no repository changes'}</p><ol className="timeline">{[...detail.events].reverse().map(e=><li key={e.sequence}><div className="timeline-dot"/><div><strong>{human(e.state)}</strong><p>{e.message}</p></div><time dateTime={e.timestamp}>{new Date(e.timestamp).toLocaleString()}</time></li>)}</ol>{!detail.events.length&&<p>No transition events recorded yet.</p>}</section>}
 {ticketDetail&&<section ref={history} className="panel board-history" aria-label="Backlog ticket details"><div className="section-title"><h2>{ticketDetail.draft.title}</h2><button onClick={closeHistory}>Close history</button></div><p>{ticketDetail.repository||defaultRepository} · revision {ticketDetail.revision} · {human(ticketDetail.state)}</p><p>{ticketDetail.draft.requirement}</p><ul>{ticketDetail.draft.acceptance_criteria?.map(c=><li key={c}>{c}</li>)}</ul>{actionError&&<p className="error" role="alert">{actionError}</p>}{ticketDetail.state==='approved'&&!ticketPlanMode&&<p>Open the ticket in its repository to confirm the paid handoff policy.</p>}{ticketDetail.state==='approved'&&ticketPlanMode&&<><label><input type="checkbox" checked={paid===handoffKey} onChange={e=>setPaid(e.target.checked?handoffKey:null)}/>{paidHandoffText(ticketPlanMode)}</label><button disabled={diskBlocked||busy||!online||!!ticketError||!handoffKey||paid!==handoffKey||!ticketDetail.readiness?.ready||ticketDetail.approved_revision!==ticketDetail.revision} onClick={()=>void handoff()}>Start SDLC run</button></>}<button onClick={()=>onBacklog(ticketDetail.id)}>Edit ticket in Backlog</button></section>}
 </div></section>;
}

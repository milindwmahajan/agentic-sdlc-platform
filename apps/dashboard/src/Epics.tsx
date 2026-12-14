import {useDiskBlocked, planApprovalLabel, selectedRepository} from './repository';
import type {ModelOption} from './ModelSettings';
import {Disclosure} from './Disclosure';
import React, {useEffect,useRef,useState} from 'react';
import {Select} from './Select';
import {ExecutionQueue} from './ExecutionQueue';
import {ExecutionWaves} from './ExecutionWaves';
import {stableJson} from './stableJson';

type Goal={title:string;outcome:string;success_criteria:string[];out_of_scope:string;constraints:string};
type Draft={title:string;requirement:string;acceptance_criteria:string[];out_of_scope:string;constraints:string;dependencies:string;questions:string[];blocked_by:any[]};
type Ticket={key:string;draft:Draft;blocked_by:{key:string;reason:string}[];priority:string;sequence:number;duplicate_notes:string;size?:string|null;likely_files?:string[]};
type Risk={failure:string;mitigation:string;verification:string;owner:string;severity:string;affects?:string[]};
type Proposal={questions:string[];tickets:Ticket[];risks:Risk[];rationale:string};
const emptyGoal:Goal={title:'',outcome:'',success_criteria:[],out_of_scope:'',constraints:''};
const emptyProposal:Proposal={questions:[],tickets:[],risks:[],rationale:''};
// Keep the newline while typing. Remove empty entries when leaving the field.
const lines=(value:string)=>value ? value.split('\n') : [];
const nonblank=(value:string)=>lines(value).filter(line=>line.trim());
const draft=():Draft=>({title:'',requirement:'',acceptance_criteria:[],out_of_scope:'',constraints:'',dependencies:'',questions:[],blocked_by:[]});
async function api(path:string,body?:unknown,key?:string){const r=await fetch('/v1/epics'+path,{method:body?'POST':'GET',headers:body?{'Content-Type':'application/json','X-SDLC-Client':'local-demo',...(key?{'Idempotency-Key':key}:{})}:{},body:body?JSON.stringify(body):undefined});const v=await r.json();if(!r.ok)throw Error(typeof v.detail==='string'?v.detail:JSON.stringify(v.detail));return v;}
type AttemptCosts = {attempts:number; priced:number; estimated_usd:number};

function costLabel(cost:AttemptCosts) {
 const attempts=cost.attempts===1?'1 attempt':cost.attempts+' attempts';
 if(!cost.priced)return attempts+' · Pricing unavailable';
 const amount='$'+cost.estimated_usd.toFixed(4);
 return cost.priced===cost.attempts
  ? attempts+' · Estimated '+amount
  : attempts+' · Partial estimate '+amount+' ('+cost.priced+' priced)';
}

type DeliveryRun = {id:string; state:string; pr?:{number:number}|null};

export function Epics({active,runs,onBacklog,onOpenRun,initialEpicId}:{active:boolean;runs:DeliveryRun[];onBacklog:(id:string)=>void;onOpenRun:(id:string)=>void;initialEpicId?:string|null}){
 const diskBlocked=useDiskBlocked();
 const [data,setData]=useState<any>({epics:[],queue:[]}),[item,setItem]=useState<any>(null),[goal,setGoal]=useState<Goal>(emptyGoal),[proposal,setProposal]=useState<Proposal>(emptyProposal);
 const [tab,setTab]=useState<"planning"|"queue">("planning"),[expandedTicket,setExpandedTicket]=useState<string|null>(null),[expandedRisk,setExpandedRisk]=useState<number|null>(null);
 const [busy,setBusy]=useState(false),[error,setError]=useState(''),[message,setMessage]=useState(''),[paid,setPaid]=useState(false),[reviewed,setReviewed]=useState(false),[answer,setAnswer]=useState(''),[pending,setPending]=useState<{key:string;body:string}|null>(null);
 const [pendingSwitch,setPendingSwitch]=useState<{kind:'new'}|{kind:'epic';epic:any}|null>(null);
 async function load(){try{const v=await api('');setData(v);return v;}catch(e){setError((e as Error).message);}}
 function select(i:any){setPendingSwitch(null);setExpandedTicket(null);setExpandedRisk(null);setItem(i);setGoal(i?.goal??emptyGoal);setProposal(i?.proposal??emptyProposal);setReviewed(false);setPaid(false);setError('');setMessage('');setAnswer('');setPending(null);}
 const [aiPlan,setAiPlan]=useState(false);
 const [planner,setPlanner]=useState('');
 const dirty=stableJson(goal)!==stableJson(item?.goal??emptyGoal)||stableJson(proposal)!==stableJson(item?.proposal??emptyProposal);
 const unsaved=dirty||!!answer.trim();
 function switchTo(target:NonNullable<typeof pendingSwitch>){
  if(target.kind==='epic'){
   select(target.epic);
  }else{
   select(null);
   setAiPlan(false);
  }
  setTab('planning');
 }
 function trySwitch(target:NonNullable<typeof pendingSwitch>){
  if(busy)return;
  if(target.kind==='epic' && target.epic.id===item?.id){setTab('planning');return;}
  if(unsaved){
   setPendingSwitch(target);
   setTab('planning');
   requestAnimationFrame(()=>document.getElementById('epic-discard')?.focus());
   return;
  }
  switchTo(target);
 }
 useEffect(()=>{
  if(!unsaved)return;
  function warn(event:BeforeUnloadEvent){event.preventDefault();event.returnValue=true;}
  function confirmSwitch(event:Event){
   if(!window.confirm('Switching repositories will discard unsaved epic changes. Switch anyway?')){
    event.preventDefault();
    return;
   }
   window.removeEventListener('beforeunload',warn);
  }
  window.addEventListener('beforeunload',warn);
  window.addEventListener('sdlc-repository-changing',confirmSwitch);
  return ()=>{
   window.removeEventListener('beforeunload',warn);
   window.removeEventListener('sdlc-repository-changing',confirmSwitch);
  };
 },[unsaved]);
 useEffect(()=>{
  if(!active){setPaid(false);setReviewed(false);return;}
  void load();
  const timer=setInterval(()=>void load(),5000);
  const controller=new AbortController();
  setPlanner('');
  fetch('/v1/model-profile',{signal:controller.signal})
   .then(response=>response.json())
   .then(profile=>{
    const id=(profile.selection??profile.catalog?.defaults)?.planner;
    const option=profile.catalog?.options?.find((o:ModelOption)=>o.id===id);
    if(option && !controller.signal.aborted)setPlanner(option.provider+' / '+option.model);
   }).catch(()=>{});
  return ()=>{clearInterval(timer);controller.abort();};
 },[active]);
 const appliedInitialRef=useRef<string|null>(null);
 useEffect(()=>{
  if(!active||!initialEpicId){appliedInitialRef.current=null;return;}
  if(busy||appliedInitialRef.current===initialEpicId)return;
  const target=data.epics.find((e:any)=>e.id===initialEpicId);
  if(target){appliedInitialRef.current=initialEpicId;setTab('planning');trySwitch({kind:'epic',epic:target});}
 },[active,initialEpicId,data.epics,busy]);
 const fresh=data.epics.find((e:any)=>e.id===item?.id);
 const stale=!!fresh&&fresh.revision>(item?.revision??0);
 const frozen=item?.state==='materialized'||['pending','running'].includes(item?.operation?.status)||(item?.state==='drafting'&&!item?.operation);
 useEffect(()=>{
  if(item&&fresh&&fresh.revision>item.revision&&!unsaved&&!busy){
   select(fresh);
   if(!fresh.last_error&&fresh.operation?.status!=='failed'&&fresh.operation?.status!=='uncertain'){
    setMessage('Latest AI proposal loaded.');
   }
  }
 },[fresh?.revision,item?.id,item?.revision,unsaved,busy]);
 async function saveNewGoal(keepPending=false){
  // Keep only the digest and nonce across a lost response or reload, never the goal text.
  const repository=selectedRepository();
  const bytes=await crypto.subtle.digest('SHA-256',new TextEncoder().encode(stableJson([repository,goal])));
  const slot='sdlc.epic.save.'+Array.from(new Uint8Array(bytes)).join('.');
  const key=sessionStorage.getItem(slot) || crypto.randomUUID();
  sessionStorage.setItem(slot,key);
  if(repository!==selectedRepository())throw Error('Repository changed. Reload before saving.');
  const saved=await api('',goal,key);
  if(!keepPending)sessionStorage.removeItem(slot);
  return {saved,key,slot};
 }
 async function createAndGenerate(){
  if(busy||!paid||!aiPlan||item||diskBlocked)return;
  setBusy(true);setError('');
  let created:any=null;
  try{
   const {saved,key,slot}=await saveNewGoal(true);
   created=saved;
   if(saved.revision!==1 || saved.state!=='draft'){
    sessionStorage.removeItem(slot);select(saved);setMessage('Recovered the previous save. Check its status before planning again.');return;
   }
   await api(`/${created.id}/generate`,{expected_revision:created.revision,answer:'',paid_acknowledged:true,request_id:key});
   sessionStorage.removeItem(slot);setPaid(false);
   const v=await load();
   const next=v?.epics.find((e:any)=>e.id===created.id)||created;
   select(next);
   setMessage('Epic saved and AI planning queued. The breakdown will load automatically once ready.');
   }catch(e){if(created){select(created);setProposal(proposal);void load();}setError((e as Error).message);}finally{setBusy(false);}
 }
 async function act(action:string){setBusy(true);setError('');try{let v;if(action==='save'){v=item?await api(`/${item.id}/commands`,{action:'edit',expected_revision:item.revision,goal,proposal}):(await saveNewGoal()).saved;}else{v=await api(`/${item.id}/commands`,{action,expected_revision:item.revision,confirmed:reviewed});}const localProposal=proposal;const localAnswer=answer;const creating=action==='save'&&!item;select(v);if(action==='save'&&!creating)setAnswer(localAnswer);if(creating&&localProposal.tickets.length)setProposal(localProposal);setMessage(action==='materialize'?'Approved tickets created exactly once. No model calls or SDLC runs started.':'Saved. Ticket approval remains separate from implementation-plan approval.');await load();if(action==='materialize')setTab('queue');}catch(e){setError((e as Error).message);setExpandedTicket('__all__');setExpandedRisk(-1);}finally{setBusy(false);}}
 async function generate(){setBusy(true);setError('');try{const content=JSON.stringify({expected_revision:item.revision,answer,paid_acknowledged:paid});const key=pending?.body===content?pending.key:crypto.randomUUID();setPending({key,body:content});await api(`/${item.id}/generate`,{...JSON.parse(content),request_id:key});setPaid(false);setPending(null);const v=await load();const next=v?.epics.find((e:any)=>e.id===item.id);if(next)select(next);setMessage('Planning queued. The breakdown will load automatically once ready; no tickets are created automatically.');}catch(e){setError((e as Error).message);}finally{setBusy(false);}}
 function ticket(index:number,value:Partial<Ticket>){setReviewed(false);setProposal({...proposal,tickets:proposal.tickets.map((t,i)=>i===index?{...t,...value}:t)});}
 function field(index:number,value:Partial<Draft>){ticket(index,{draft:{...proposal.tickets[index].draft,...value}});}
 function risk(index:number,value:Partial<Risk>){setReviewed(false);setProposal({...proposal,risks:proposal.risks.map((r,i)=>i===index?{...r,...value}:r)});}
 const pendingEpics=data.epics.filter((e:any)=>!['materialized','archived'].includes(e.state));
 const epicStep = !item ? 0 : ['approved','materialized'].includes(item.state) ? 3 : item.state === 'ready_for_approval' || proposal.risks.length > 0 ? 2 : 1;
 const generateHint = dirty ? 'Save your epic revision before running AI planning.' : stale ? 'Load the latest proposal before generating.' : frozen ? 'This epic cannot be edited in its current state.' : !paid ? 'Check the paid authorization box above to enable generation.' : item?.generated && item.rounds >= 3 ? 'Maximum of 3 AI clarification rounds reached.' : item?.generated && !answer.trim() ? 'Enter clarification answers above to refine the proposal.' : '';
 const approvalHint = !item ? '' : dirty ? 'Save your epic revision before submitting or approving.' : stale ? 'Load the latest revision before submitting or approving.' : ['draft','needs_clarification'].includes(item.state) ? 'Click "Submit breakdown for approval" when stories and risks are ready.' : item.state === 'ready_for_approval' && !reviewed ? 'Check the review confirmation box above to enable approval.' : item.state === 'approved' ? 'Click "Create approved backlog tickets" to move these stories to the execution queue.' : '';
 if(!active)return null;
 const deliveries=data.queue.filter((q:any)=>item?.items?.includes(q.id));
 const linkedRuns=deliveries.map((q:any)=>runs.find(run=>run.id===q.run_id));
 const costs:Record<string,AttemptCosts>=data.delivery_costs??{};
 const total:AttemptCosts={attempts:0,priced:0,estimated_usd:0};
 for(const id of item?.items??[]){
  const cost=costs[id];
  if(!cost)continue;
  total.attempts+=cost.attempts;
  total.priced+=cost.priced;
  total.estimated_usd+=cost.estimated_usd;
 }
 const validGoal=goal.title.trim().length>=3&&goal.outcome.trim().length>=10&&goal.success_criteria.some(c=>c.trim());
 const plannerPreview=<p className="helper">Repository <strong>{selectedRepository()}</strong> · Planner {planner||'see Model configuration'} · One call per request. Token usage determines the cost.</p>;
 return <div className="epic-workspace">
 {item?.delivery&&item.delivery.state!=='open'&&<p className="notice" role="status">This epic is {item.delivery.state}. Reopen it in Product Owner before changing or starting its stories.</p>}
 <div role="tablist" aria-label="Epic workspace views" className="workspace-tabs">{(['planning','queue'] as const).map((view,index)=><button key={view} role="tab" id={'epic-tab-'+view} aria-controls={'epic-panel-'+view} aria-selected={tab===view} tabIndex={tab===view?0:-1} onClick={()=>setTab(view)} onKeyDown={e=>{if(['ArrowLeft','ArrowRight','Home','End'].includes(e.key)){e.preventDefault();const next=e.key==='Home'?'planning':e.key==='End'?'queue':view==='planning'?'queue':'planning';setTab(next);document.getElementById('epic-tab-'+next)?.focus();}}}>{index===0?'Epic planning':`Execution queue (${data.queue.length})`}</button>)}</div>
 {error&&<p className="error" role="alert">{error}</p>}{message&&<p className="notice status-banner" role="status">{message}</p>}
 <div role="tabpanel" id="epic-panel-planning" aria-labelledby="epic-tab-planning" hidden={tab!=='planning'}>
 <section className="panel" aria-label="Epic planning"><ol className="epic-stepper">{[['Goal','#epic-goal'],['Clarify & Propose','#epic-stories'],['Pre-Mortem & Dependencies','#epic-dependencies'],['Approve & Materialize','#epic-approval']].map(([stepTitle,target],idx)=><li key={stepTitle} className={idx<epicStep||item?.state==='materialized'?'done':idx===epicStep?'current':'pending'}><button type="button" className="epic-step-btn" onClick={()=>(document.querySelector(target)??document.querySelector('.authoring-options'))?.scrollIntoView({behavior:'smooth',block:'start'})}>{stepTitle}</button></li>)}</ol><h2>Epic planning</h2><p>Define the outcome → clarify → propose tickets and dependencies → pre-mortem → human approval → execution queue.</p><p>Choose a planning method below. Your work stays in this tab when you switch workspaces. Save before reloading.</p>
 <div className="actions"><button disabled={busy} onClick={()=>trySwitch({kind:'new'})}>New epic</button><button onClick={load}>Refresh epics</button></div>
 {pendingSwitch&&<div id="epic-discard" tabIndex={-1} className="inline-confirm warning" role="region" aria-label="Unsaved epic changes"><p>You have unsaved changes on this epic. Switching will discard them.</p><div className="actions"><button type="button" className="danger" onClick={()=>switchTo(pendingSwitch)}>Discard edits &amp; switch</button><button type="button" onClick={()=>setPendingSwitch(null)}>Stay on current epic</button></div></div>}
 <div className="epic-layout"><nav aria-label="Epics">{data.epics.map((e:any)=><button aria-current={item?.id===e.id?'true':undefined} key={e.id} onClick={()=>trySwitch({kind:'epic',epic:e})}>{e.goal.title}<small>{e.state.replaceAll('_',' ')} · v{e.revision}</small></button>)}{!data.epics.length&&<p>No epics yet. Start with a business outcome.</p>}</nav>
 <div className="epic-content"><header className="epic-overview"><p className="eyebrow">PRODUCT GOAL</p><h2>{goal.title||"New epic"}</h2><p>{goal.outcome||"Define the outcome, then shape the stories needed to deliver it."}</p><div className="epic-metrics"><span>{proposal.tickets.length} stories</span><span>{proposal.risks.length} risks</span><span>{proposal.questions.length + proposal.tickets.reduce((n,t)=>n+t.draft.questions.length,0)} open questions</span></div>{item?.items?.length>0&&(()=>{const epicQueue=data.queue.filter((q:any)=>item.items.includes(q.id));const mergedCount=epicQueue.filter((q:any)=>q.status==='merged'||q.group==='completed').length;const activeCount=epicQueue.filter((q:any)=>q.group==='in_progress').length;const blockedCount=epicQueue.filter((q:any)=>q.group==='blocked').length;const totalCount=item.items.length;const pct=Math.round((mergedCount/Math.max(1,totalCount))*100);return <div className="epic-progress" aria-label="Epic delivery progress"><div className="epic-progress-bar"><span style={{width:`${pct}%`}}/></div><small>{mergedCount}/{totalCount} stories merged · {activeCount} in progress · {blockedCount} blocked</small></div>;})()}</header><nav className="epic-section-nav" aria-label="Epic sections">{([['#epic-goal','Overview'],['#epic-stories',`Stories (${proposal.tickets.length})`],['#epic-dependencies','Dependencies'],['#epic-risks',`Risks (${proposal.risks.length})`],['#epic-approval','Review & approval']] as const).map(([target,label])=><a key={target} href={target} onClick={e=>{e.preventDefault();(document.querySelector(target)??document.querySelector('.authoring-options'))?.scrollIntoView({behavior:'smooth',block:'start'});}}>{label}</a>)}</nav><h3>{item?`${item.state.replaceAll('_',' ')} · revision ${item.revision}`:'New product goal'}</h3>
 {item?.operation&&<p className="notice status-banner" role="status">AI operation: {item.operation.status}. {item.operation.message} Updates load automatically when finished (unless you have unsaved edits). Failed or unconfirmed calls are never retried automatically.</p>}
 {item?.rejected_plans?.map((call:{job_id:string;tokens:number|null;estimated_usd:[number,number]|null})=>
   <p className="helper" key={call.job_id}>Rejected planning response · {call.tokens==null?'Token count unavailable':call.tokens.toLocaleString()+' tokens'} · {call.estimated_usd?'Estimated $'+call.estimated_usd[0].toFixed(4)+'–$'+call.estimated_usd[1].toFixed(4):'Price unknown'}. This call completed and may be billed.</p>
 )}
 {item?.last_error&&<p className="error" role="alert">{item.last_error}</p>}
 {stale&&<p className="notice status-banner" role="status">A newer revision is available. <button onClick={()=>select(fresh)}>Load latest proposal</button> Unsaved local edits will be replaced.</p>}

 {deliveries.length>0&&<section className="epic-section story-delivery" aria-label="Story delivery">
  <h3>Story delivery</h3>
  {deliveries.map((q:any,index:number)=>{
   const run=linkedRuns[index];
   return <div className="actions" key={q.id}>
    <button onClick={()=>onBacklog(q.id)}>{q.title}</button>
    <span>{(run?.state??q.status).replaceAll('_',' ').replace(/^pr /,'PR ')}</span>
    {costs[q.id]&&<span>{costLabel(costs[q.id])}</span>}
    {q.run_id&&<button onClick={()=>onOpenRun(q.run_id)}>{run?.pr?'View run and PR #'+run.pr.number:'View run evidence'}</button>}
   </div>;
  })}
  {total.attempts>0&&<div className="helper" aria-label="Delivery cost summary">
   <strong>Live delivery · {costLabel(total)}</strong>
   <p>Includes linked attempts across ticket revisions, including failed runs and retries. Epic planning is excluded.</p>
  </div>}
  <button onClick={()=>setTab('queue')}>Open execution queue</button>
 </section>}
 <fieldset disabled={busy||frozen} className="epic-fields">
 <section id="epic-goal" onChange={()=>setPaid(false)} className="epic-section" aria-label="Epic overview"><h3>Overview</h3><p>The business outcome and boundaries for this epic.</p><label>Epic title<input value={goal.title} maxLength={120} onChange={e=>setGoal({...goal,title:e.target.value})}/></label>
 <label>Business outcome<textarea value={goal.outcome} onChange={e=>setGoal({...goal,outcome:e.target.value})}/></label>
 <label>Success criteria (one per line)<textarea value={goal.success_criteria.join('\n')} onChange={e=>setGoal({...goal,success_criteria:lines(e.target.value)})} onBlur={e=>setGoal({...goal,success_criteria:nonblank(e.target.value)})}/></label>
 <Disclosure title="Scope boundaries & constraints" attention={!!error}>
 <label>Epic out of scope<textarea maxLength={1000} value={goal.out_of_scope} onChange={e=>setGoal({...goal,out_of_scope:e.target.value})}/></label>
 <label>Epic constraints<textarea aria-label="Epic constraints" maxLength={1000} value={goal.constraints} onChange={e=>setGoal({...goal,constraints:e.target.value})}/></label>
 </Disclosure></section>
 </fieldset>
 {!item&&!validGoal&&<p className="helper">Enter a title (3+ characters), an outcome (10+ characters) and at least one success criterion.</p>}
 {!item&&<fieldset className="planning-method" disabled={busy}>
  <legend>How would you like to plan?</legend>
  <p className="helper">{aiPlan?'Save the goal and request one paid proposal. Review the stories before creating tickets.':'Save a free draft, then add your own stories. You can switch to AI later.'}</p>
  <label><input type="radio" name="method" checked={!aiPlan} onChange={()=>{setAiPlan(false);setPaid(false);}}/>Write stories manually · Free</label>
  <label><input type="radio" name="method" checked={aiPlan} onChange={()=>setAiPlan(true)}/>Plan with AI · Paid</label>
 </fieldset>}
 {busy&&<p role="status">Saving your request…</p>}
 <div className="authoring-options">{!item&&!aiPlan&&<section className="authoring-card"><h3>Manual authoring · No model cost</h3><p>Define the goal, propose small tickets and review the risks. Save a draft to start adding stories.</p>
 <button className="primary" disabled={busy||!validGoal} onClick={()=>act('save')}>Create epic</button>
 <button title="Demo only · fills this form without saving" disabled={busy||dirty} onClick={()=>{setItem(null);setGoal({title:'Reliable task management',outcome:'Enable users to find and update tasks without losing existing behavior.',success_criteria:['Users can retrieve a task by UUID','Users can rename a task with validated input','Existing list and health behavior remains unchanged'],out_of_scope:'Authentication, persistence and deployment changes',constraints:'Use existing store contracts; manual merge required'});setProposal({questions:[],rationale:'Establish retrieval before mutation so each change can be independently verified.',tickets:[{key:'T1',draft:{...draft(),title:'Retrieve a task by UUID',requirement:'Allow clients to retrieve a single existing task.',acceptance_criteria:['GET /tasks/{id} returns the stored task with HTTP 200','Unknown UUID returns HTTP 404 without mutation']},priority:'high',sequence:10,size:'S',likely_files:['src/task_tracker/api.py','tests/test_tasks.py'],blocked_by:[],duplicate_notes:'Compare against existing open issues before approval.'},{key:'T2',draft:{...draft(),title:'Rename a task safely',requirement:'Allow clients to update a task title while preserving identity and status.',acceptance_criteria:['PATCH /tasks/{id} changes only the title','Invalid blank title returns HTTP 422 without mutation']},priority:'medium',sequence:20,size:'M',likely_files:['src/task_tracker/api.py','src/task_tracker/store.py','tests/test_tasks.py'],blocked_by:[{key:'T1',reason:'Retrieve the task to verify the update contract'}],duplicate_notes:'Review repository endpoints before approval.'},{key:'T3',draft:{...draft(),title:'Verify concurrent task updates',requirement:'Ensure task mutation preserves the shared store contract under concurrency.',acceptance_criteria:['Concurrent updates preserve all task IDs','Existing retrieval and list tests remain green']},priority:'medium',sequence:30,size:'S',likely_files:['src/task_tracker/store.py','tests/test_tasks.py'],blocked_by:[{key:'T2',reason:'Requires the mutation endpoint'}],duplicate_notes:'Extend existing concurrency coverage where present.'}],risks:[{failure:'Concurrent changes lose task data',mitigation:'Preserve existing lock and identity invariants',verification:'Run deterministic concurrent mutation regression tests',owner:'Implementation engineer',severity:'high',affects:['T2','T3']},{failure:'New endpoints change existing responses',mitigation:'Keep current response contracts and add focused regression checks',verification:'Run existing list and health tests unchanged',owner:'Independent test author',severity:'medium',affects:['T1','T2']}]});setReviewed(false);setPaid(false);setError('');setMessage('Sample loaded locally. Nothing saved, approved, published or started. Create the epic, then save its proposed breakdown.');}}>Load sample epic (no cost)</button></section>}
 {item? !frozen&&<section className="authoring-card">{diskBlocked&&<p role="status">AI planning unavailable. Check System health or continue manually.</p>}{plannerPreview}<h3>AI epic planner (optional paid call)</h3><p>Reads the repository baseline and existing tickets, proposes dependencies and a pre-mortem. Up to three clarification rounds; manual authoring stays available.</p><label>Clarification answers<textarea disabled={busy} value={answer} onChange={e=>{setAnswer(e.target.value);setPaid(false);}}/></label><label><input type="checkbox" checked={paid} disabled={busy} onChange={e=>setPaid(e.target.checked)}/>I authorize one paid epic planning call using the configured planning model.</label><button disabled={diskBlocked||busy||dirty||stale||frozen||!paid||(item.generated&&(item.rounds>=3||!answer.trim()))} onClick={generate}>Generate / refine epic proposal</button>{generateHint&&<p className="helper">{generateHint}</p>}<p>Clarification rounds used: {item.rounds}/3.</p></section>:aiPlan&&<section className="authoring-card">{plannerPreview}<h3>AI epic planner (optional paid call)</h3><p>Reads scoped repository source, manifests, and open GitHub issues to propose grounded stories, sizes, dependencies, and a pre-mortem.</p><label><input type="checkbox" checked={paid} disabled={busy} onChange={e=>setPaid(e.target.checked)}/>I authorize creating this epic and running one paid epic planning call.</label><button className="primary" disabled={diskBlocked||busy||!paid||!validGoal} onClick={createAndGenerate}>{busy?'Saving and requesting proposal…':'Save Goal & Generate AI Proposal'}</button></section>}</div>
 <fieldset disabled={busy||frozen} className="epic-fields">
 {(item||proposal.tickets.length>0)&&<><h3>Clarification & proposed breakdown</h3><label>Unresolved epic questions<textarea aria-label="Unresolved epic questions" value={proposal.questions.join('\n')} onChange={e=>setProposal({...proposal,questions:lines(e.target.value)})} onBlur={e=>setProposal({...proposal,questions:nonblank(e.target.value)})}/></label><p>For manual clarification, update the goal and tickets, then remove only resolved questions. AI refinement uses your answers below.</p>
 <Disclosure title="Breakdown rationale"> <label>Breakdown rationale<textarea value={proposal.rationale} onChange={e=>setProposal({...proposal,rationale:e.target.value})}/></label></Disclosure>
 <section id="epic-stories" className="epic-section stories-section" aria-label="Epic stories"><div className="epic-section-heading"><h3>Stories ({proposal.tickets.length})</h3><span className="badge">Proposed scope</span></div><p>Each story is a separately reviewable piece of this epic. Read the scope below; expand to edit.</p>{!proposal.tickets.length&&<p className="epic-empty">No stories yet. Add a story or use the AI planner to propose a breakdown.</p>}
 {proposal.tickets.map((t,index)=>{const ticketTone=t.draft.questions.length?'blush':(t.draft.title.trim()&&t.draft.requirement.trim()&&t.draft.acceptance_criteria.length)?'mint':'warm';return <article className="epic-ticket" id={'epic-ticket-'+t.key} data-tone={ticketTone} key={index}><div className="ticket-summary"><h3><span className="badge">{t.key}</span> {t.draft.title||"New ticket"}</h3><span className={`badge priority-${t.priority}`}>{t.priority} priority</span>{t.size&&<span className="badge">Size {t.size}</span>}<span className="badge">Order {t.sequence}</span><span className="badge">{t.draft.title.trim()&&t.draft.requirement.trim()&&t.draft.acceptance_criteria.length&&!t.draft.questions.length?"Ready for review":"Needs detail"}</span>{t.blocked_by.map(d=><span className="badge attention" key={d.key}>Blocked by {d.key}</span>)}</div>
 {t.draft.questions.length>0&&<p className="attention-text" role="status">Unanswered questions: {t.draft.questions.join(' · ')}</p>}
 {(t.likely_files?.length||0)>0&&<div className="file-chips">{t.likely_files!.map(f=><code className="file-chip" key={f}>{f}</code>)}</div>}
 <div className="story-readable"><p>{t.draft.requirement||"Add a requirement to explain this story."}</p><details className="story-criteria"><summary>Acceptance criteria ({t.draft.acceptance_criteria.length})</summary>{t.draft.acceptance_criteria.length?<ul>{t.draft.acceptance_criteria.map((ac,i)=><li key={i}>{ac}</li>)}</ul>:<p>No acceptance criteria yet.</p>}</details></div><details className="compact-editor" open={expandedTicket===t.key||expandedTicket==='__all__'}><summary role="button" aria-expanded={expandedTicket===t.key||expandedTicket==='__all__'} aria-controls={'ticket-editor-'+t.key} onClick={e=>{e.preventDefault();setExpandedTicket(expandedTicket===t.key?null:t.key);}}>Review / edit ticket {t.key}</summary>
 <div id={'ticket-editor-'+t.key} hidden={expandedTicket!==t.key&&expandedTicket!=='__all__'}>
 <label>Ticket {t.key} title<input value={t.draft.title} onChange={e=>field(index,{title:e.target.value})}/></label>
 <label>Ticket {t.key} requirement<textarea value={t.draft.requirement} onChange={e=>field(index,{requirement:e.target.value})}/></label>
 <label>Ticket {t.key} acceptance criteria<textarea value={t.draft.acceptance_criteria.join('\n')} onChange={e=>field(index,{acceptance_criteria:lines(e.target.value)})} onBlur={e=>field(index,{acceptance_criteria:nonblank(e.target.value)})}/></label>
 <details className="ticket-secondary"><summary>Edit ticket details</summary>
 {(['out_of_scope','constraints','dependencies'] as const).map(k=><label key={k}>Ticket {t.key} {k.replaceAll('_',' ')}<textarea value={t.draft[k]} onChange={e=>field(index,{[k]:e.target.value})}/></label>)}
 <label>Ticket {t.key} unresolved questions<textarea value={t.draft.questions.join('\n')} onChange={e=>field(index,{questions:lines(e.target.value)})} onBlur={e=>field(index,{questions:nonblank(e.target.value)})}/></label>
 <div className="actions"><label>Ticket {t.key} priority<Select value={t.priority} onChange={e=>ticket(index,{priority:e.target.value})}>{['high','medium','low'].map(v=><option key={v}>{v}</option>)}</Select></label><label>Ticket {t.key} size<Select aria-label={`Ticket ${t.key} size`} value={t.size||''} onChange={e=>ticket(index,{size:e.target.value||null})}><option value="">Unspecified</option>{['S','M','L'].map(v=><option key={v} value={v}>{v}</option>)}</Select></label><label>Ticket {t.key} sequence<input type="number" min={0} max={10000} value={t.sequence} onChange={e=>ticket(index,{sequence:Number(e.target.value)})}/></label></div>
 <label>Ticket {t.key} likely files (one per line)<textarea value={(t.likely_files||[]).join('\n')} onChange={e=>ticket(index,{likely_files:lines(e.target.value)})} onBlur={e=>ticket(index,{likely_files:nonblank(e.target.value)})}/></label>
 <label>Ticket {t.key} duplicate review<textarea value={t.duplicate_notes} onChange={e=>ticket(index,{duplicate_notes:e.target.value})}/></label>
 </details>
 <p>Hard prerequisites (confirmed merge required). Sequence alone does not block a ticket.</p>
 {proposal.tickets.filter(other=>other.key!==t.key).map(other=>{const edge=t.blocked_by.find(d=>d.key===other.key);return <div key={other.key}><label><input type="checkbox" checked={!!edge} onChange={e=>ticket(index,{blocked_by:e.target.checked?[...t.blocked_by,{key:other.key,reason:''}]:t.blocked_by.filter(d=>d.key!==other.key)})}/>Blocked by {other.key}: {other.draft.title||'Untitled'}</label>{edge&&<label>Reason {t.key} depends on {other.key}<input value={edge.reason} onChange={e=>ticket(index,{blocked_by:t.blocked_by.map(d=>d.key===other.key?{...d,reason:e.target.value}:d)})}/></label>}</div>})}
 <button className="danger" onClick={()=>setProposal({...proposal,tickets:proposal.tickets.filter((_,i)=>i!==index).map(x=>({...x,blocked_by:x.blocked_by.filter(d=>d.key!==t.key)})),risks:proposal.risks.map(r=>r.affects?.includes(t.key)?{...r,affects:r.affects.filter(k=>k!==t.key)}:r)})}>Remove ticket {t.key}</button></div></details></article>;})}
 <button disabled={proposal.tickets.length>=10} onClick={()=>{let n=1;while(proposal.tickets.some(t=>t.key===`T${n}`))n++;setExpandedTicket(`T${n}`);setProposal({...proposal,tickets:[...proposal.tickets,{key:`T${n}`,draft:{...draft(),constraints:goal.constraints,out_of_scope:goal.out_of_scope},blocked_by:[],priority:'medium',sequence:n*10,duplicate_notes:'',size:null,likely_files:[]}]});}}>Add proposed ticket</button>
 </section><section id="epic-dependencies" className="epic-section" aria-label="Epic dependencies"><h3>Dependencies &amp; execution order</h3>{!proposal.tickets.length&&<p>Add stories to see their execution order.</p>}<ExecutionWaves tickets={proposal.tickets} onSelectTicket={key=>{setExpandedTicket(key);document.getElementById('epic-ticket-'+key)?.scrollIntoView({behavior:'smooth',block:'center'});}}/></section><section id="epic-risks" className="epic-section risks-section" aria-label="Epic risks"><div className="epic-section-heading"><h3>Risks ({proposal.risks.length})</h3><span className="badge">Pre-mortem review</span></div>{!proposal.risks.length&&<p className="epic-empty">No risks recorded. Review potential failures before approving the breakdown.</p>}<p>Imagine delivery failed. What caused it, who owns the mitigation, and how will we verify it? This planning review does not replace independent code or security review.</p>
 {proposal.risks.map((r,i)=><article className="epic-risk" data-tone={r.severity==='high'?'blush':r.severity==='medium'?'amber':'sky'} key={i}><div className="ticket-summary"><h3>Risk {i+1} <span className={`badge priority-${r.severity}`}>{r.severity} severity</span></h3>{(r.affects?.length||0)>0&&<span className="badge">Affects {r.affects!.join(', ')}</span>}</div><p>{r.failure||'Describe this risk before approval.'}</p><dl className="risk-readable"><div><dt>Mitigation</dt><dd>{r.mitigation||'Not defined'}</dd></div><div><dt>Verification</dt><dd>{r.verification||'Not defined'}</dd></div><div><dt>Owner</dt><dd>{r.owner||'Unassigned'}</dd></div></dl><details className="compact-editor" open={expandedRisk===i||expandedRisk===-1}><summary role="button" aria-expanded={expandedRisk===i||expandedRisk===-1} aria-controls={'risk-editor-'+i} onClick={e=>{e.preventDefault();setExpandedRisk(expandedRisk===i?null:i);}}>Review / edit risk {i+1}</summary><div id={'risk-editor-'+i} hidden={expandedRisk!==i&&expandedRisk!==-1}>{(['failure','mitigation','verification','owner'] as const).map(k=><label key={k}>Risk {i+1} {k}<textarea aria-label={`Risk ${i+1} ${k}`} value={r[k]} onChange={e=>risk(i,{[k]:e.target.value})}/></label>)}<label>Risk {i+1} affects (ticket keys, comma separated)<input aria-label={`Risk ${i+1} affects`} value={(r.affects||[]).join(', ')} onChange={e=>risk(i,{affects:e.target.value.split(',').map(x=>x.trim()).filter(Boolean)})}/></label><label>Risk {i+1} severity<Select value={r.severity} onChange={e=>risk(i,{severity:e.target.value})}>{['high','medium','low'].map(v=><option key={v}>{v}</option>)}</Select></label><button onClick={()=>setProposal({...proposal,risks:proposal.risks.filter((_,j)=>j!==i)})}>Remove risk {i+1}</button></div></details></article>)}
 <button disabled={proposal.risks.length>=12} onClick={()=>{setExpandedRisk(proposal.risks.length);setProposal({...proposal,risks:[...proposal.risks,{failure:'',mitigation:'',verification:'',owner:'Product owner',severity:'medium',affects:[]}]});}}>Add pre-mortem risk</button></section></>}
 </fieldset>
 {item&&<section id="epic-approval" className="epic-section approval-section" aria-label="Epic review and approval"><h3>Review &amp; approval</h3><p>Approve the ticket scopes for this revision. {planApprovalLabel(data.plan_approval_mode)} Starting a live run requires paid authorization.</p><div className="actions"><button className={!item||dirty?'primary':undefined} disabled={busy||frozen||stale} onClick={()=>act('save')}>Save epic revision</button>{item&&<button className={item&&!dirty&&['draft','needs_clarification'].includes(item.state)?'primary':undefined} disabled={busy||dirty||stale||frozen||!['draft','needs_clarification'].includes(item.state)} onClick={()=>act('ready')}>Submit breakdown for approval</button>}</div>
 {dirty&&<p>Unsaved changes invalidate review confirmation. Save before approval or generation.</p>}
 {item&&<><label><input type="checkbox" checked={reviewed&&!dirty&&!stale} disabled={dirty||stale||item.state!=='ready_for_approval'} onChange={e=>setReviewed(e.target.checked)}/>I reviewed every ticket, dependency, duplicate note and pre-mortem mitigation for this revision.</label><div className="actions"><button className={item&&!dirty&&item.state==='ready_for_approval'?'primary':undefined} disabled={busy||dirty||stale||!reviewed||item.state!=='ready_for_approval'} onClick={()=>act('approve')}>Approve epic breakdown</button><button className={item&&!dirty&&item.state==='approved'?'primary':undefined} disabled={busy||dirty||stale||item.state!=='approved'} onClick={()=>act('materialize')}>Create approved backlog tickets</button></div>
 {approvalHint&&<p className="helper">{approvalHint}</p>}
 {item.items?.length>0&&<p>{item.items.length} tickets created. Use the Execution queue tab; no runs started automatically.</p>}
</>}
 </section>}
 </div></div></section></div>
 <div role="tabpanel" id="epic-panel-queue" aria-labelledby="epic-tab-queue" hidden={tab!=='queue'}><ExecutionQueue queue={data.queue} pendingEpics={pendingEpics} refresh={load} api={api} onBacklog={onBacklog} onOpenRun={onOpenRun} onOpenEpic={id=>{const target=data.epics.find((e:any)=>e.id===id);if(target)trySwitch({kind:'epic',epic:target});}} planApprovalMode={data.plan_approval_mode||'manual'}/></div>
 </div>;
}

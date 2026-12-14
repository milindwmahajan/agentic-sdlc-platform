import {test,expect} from './fixtures';
async function setup(page:any){
 let epics:any[]=[],queue:any[]=[];const calls:any[]=[];
 await page.route('**/v1/**',(r:any)=>{const path=new URL(r.request().url()).pathname;const post=r.request().method()==='POST';const body=post?r.request().postDataJSON():null;
 if(path==='/v1/epics'&&!post)return r.fulfill({json:{epics,queue}});
 if(path==='/v1/epics'&&post){epics=[{id:'e1',goal:body,proposal:{questions:[],tickets:[],risks:[],rationale:''},revision:1,state:'draft',rounds:0,items:[]}];return r.fulfill({json:epics[0]});}
 if(path==='/v1/epics/e1/commands'){calls.push(body);let e=epics[0];if(body.action==='edit')e={...e,goal:body.goal,proposal:body.proposal,revision:e.revision+1,state:'draft'};if(body.action==='ready')e={...e,state:'ready_for_approval'};if(body.action==='approve')e={...e,state:'approved'};if(body.action==='materialize'){e={...e,state:'materialized',items:['t1','t2']};queue=e.proposal.tickets.map((t:any,i:number)=>({id:`t${i+1}`,title:t.draft.title,revision:1,priority:t.priority,sequence:t.sequence,schedule_revision:0,status:i?'blocked':'ready_to_start',blockers:i?['List tasks v1: awaiting confirmed merge']:[]}));}epics=[e];return r.fulfill({json:e});}
 if(path==='/v1/epics/e1/generate'){calls.push(body);epics=[{...epics[0],revision:2,state:'needs_clarification',generated:true,proposal:{...epics[0].proposal,questions:['Which task statuses are allowed?']}}];return r.fulfill({status:202,json:{id:'job1'}});}
 if(path.startsWith('/v1/epics/queue/')){calls.push(body);return r.fulfill({json:{}});}
 if(path==='/v1/backlog')return r.fulfill({json:{items:[],jobs:[],sessions:[],publish_capability:{}}});
 return r.fulfill({json:path.endsWith('/health')?{status:'ok'}:path.endsWith('/status')?{ready:true}:[]});
 });
 await page.goto('/');await page.getByRole('button',{name:'Epics & Queue',exact:true}).click();return calls;
}
async function create(page:any){await page.getByLabel('Epic title',{exact:true}).fill('Manage tasks');await page.getByLabel('Business outcome',{exact:true}).fill('Allow users to manage stored tasks safely');await page.getByLabel('Success criteria (one per line)',{exact:true}).fill('Users can list and retrieve tasks');await page.getByRole('button',{name:'Create epic',exact:true}).click();}
test('manual epic breakdown premortem approval and dependency queue',async({page})=>{
 const calls=await setup(page);await create(page);
 for(const key of ['T1','T2']){await page.getByRole('button',{name:'Add proposed ticket',exact:true}).click();await page.getByLabel(`Ticket ${key} title`,{exact:true}).fill(key==='T1'?'List tasks':'Retrieve task');await page.getByLabel(`Ticket ${key} requirement`,{exact:true}).fill('Allow read-only task retrieval');await page.getByLabel(`Ticket ${key} acceptance criteria`,{exact:true}).fill('Returns HTTP 200 and stored task data');}
 await page.getByRole('checkbox',{name:'Blocked by T1: List tasks',exact:true}).check();await page.getByLabel('Reason T2 depends on T1',{exact:true}).fill('Requires the listing regression contract');
 await page.getByRole('button',{name:'Add pre-mortem risk',exact:true}).click();await page.getByLabel('Risk 1 failure',{exact:true}).fill('Concurrent writes lose tasks');await page.getByLabel('Risk 1 mitigation',{exact:true}).fill('Use existing lock');await page.getByLabel('Risk 1 verification',{exact:true}).fill('Run concurrency tests');
 await page.getByRole('button',{name:'Save epic revision',exact:true}).click();await page.getByRole('button',{name:'Submit breakdown for approval',exact:true}).click();
 await expect(page.getByRole('button',{name:'Approve epic breakdown',exact:true})).toBeDisabled();await page.getByRole('checkbox',{name:/I reviewed every ticket/}).check();await page.getByRole('button',{name:'Approve epic breakdown',exact:true}).click();await page.getByRole('button',{name:'Create approved backlog tickets',exact:true}).click();
 await expect(page.getByRole('region',{name:'Execution queue'})).toContainText('ready to start');await expect(page.getByRole('region',{name:'Execution queue'})).toContainText('awaiting confirmed merge');await page.getByRole('tab',{name:'Epic planning',exact:true}).click();await expect(page.getByRole('button',{name:'Create approved backlog tickets',exact:true})).toBeDisabled();await page.getByRole('button',{name:'Review / edit ticket T1',exact:true}).click();await expect(page.getByLabel('Ticket T1 title',{exact:true})).toBeVisible();await expect(page.getByLabel('Ticket T1 title',{exact:true})).toBeDisabled();expect(calls.find((c:any)=>c.action==='approve').confirmed).toBe(true);expect(calls.find((c:any)=>c.action==='edit').proposal.tickets[1].blocked_by[0].key).toBe('T1');expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
});
test('AI drafting is explicit and clarification remains editable',async({page})=>{
 const calls=await setup(page);await create(page);await page.getByText('AI epic planner (optional paid call)',{exact:true}).click();await expect(page.getByRole('button',{name:'Generate / refine epic proposal',exact:true})).toBeDisabled();await page.getByRole('checkbox',{name:/I authorize one paid epic/}).check();await page.getByRole('button',{name:'Generate / refine epic proposal',exact:true}).click();await expect(page.getByLabel('Unresolved epic questions',{exact:true})).toHaveValue('Which task statuses are allowed?');expect(calls.at(-1).paid_acknowledged).toBe(true);
});
for(const theme of ['light','dark'])test(`epic workspace ${theme} theme is readable and responsive`,async({page})=>{
 await page.addInitScript(t=>localStorage.setItem('sdlc-theme',t),theme);await setup(page);await create(page);await expect(page.locator('html')).toHaveAttribute('data-theme',theme);await page.getByRole('button',{name:'Add proposed ticket',exact:true}).click();await expect(page.getByLabel('Ticket T1 title',{exact:true})).toBeVisible();expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
});
test('sample stays local, preserves proposal on create, and exposes dependency waves',async({page})=>{
 const calls=await setup(page);
 await page.getByRole('button',{name:'Load sample epic (no cost)',exact:true}).click();
 expect(calls).toHaveLength(0);
 await expect(page.getByRole('region',{name:'Execution waves'})).toContainText('Wave 3');
 await expect(page.getByRole('region',{name:'Execution waves'})).toContainText('T2 must merge');
 await page.getByRole('button',{name:'Review / edit ticket T1',exact:true}).click();
 await expect(page.getByLabel('Ticket T1 out of scope',{exact:true})).not.toBeVisible();
 await page.getByText('Edit ticket details',{exact:true}).first().click();
 await expect(page.getByLabel('Ticket T1 out of scope',{exact:true})).toBeVisible();
 await page.getByRole('button',{name:'Create epic',exact:true}).click();
 await page.getByRole('button',{name:'Review / edit ticket T1',exact:true}).click();
 await expect(page.getByLabel('Ticket T1 title',{exact:true})).toHaveValue('Retrieve a task by UUID');
 await expect(page.getByRole('button',{name:'Submit breakdown for approval',exact:true})).toBeDisabled();
 await page.getByRole('button',{name:'Save epic revision',exact:true}).click();
 await expect(page.getByText(/Saved\. Ticket approval/)).toBeVisible();
 expect(calls.at(-1).proposal.tickets).toHaveLength(3);
 expect(calls.some((c:any)=>c.paid_acknowledged||c.action==='approve')).toBe(false);
 expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
});
test('lifecycle navigation remains ordered and journey links navigate',async({page})=>{
 await setup(page);
 const names=await page.getByRole('navigation',{name:'Main navigation',exact:true}).getByRole('button').allTextContents();
 expect(names.slice(0,4)).toEqual(['Product Owner','Epics & Queue','Backlog','Ticket intake']);
 const journey=page.getByRole('navigation',{name:'SDLC journey'});
 await expect(journey.getByRole('button')).toHaveCount(6);
 await journey.getByRole('button',{name:/Backlog & Queue/}).click();
 await expect(page.getByRole('heading',{name:'Product backlog',level:1})).toBeVisible();
});
test('queue handoff requires explicit revision-bound paid acknowledgement',async({page})=>{
 await setup(page);let handoffs=0;
 await page.route('**/v1/epics',r=>r.fulfill({json:{epics:[],queue:[{id:'q1',title:'Ready task',revision:2,priority:'high',sequence:20,status:'ready_to_start',group:'ready',blockers:[],next_up:true,can_start:true,schedule_revision:0},{id:'q2',title:'Merged task',revision:1,priority:'high',sequence:10,status:'merged',group:'completed',blockers:[],schedule_revision:0}]}}));
 await page.route('**/v1/backlog/q1/handoff',r=>{handoffs++;expect(r.request().postDataJSON().approved_revision).toBe(2);return r.fulfill({json:{id:'new-run'}});});
 await page.getByRole('button',{name:'Refresh epics',exact:true}).click();
 await page.getByRole('tab',{name:/Execution queue/}).click();
 await expect(page.getByText('Ready · NEXT UP',{exact:true})).toBeVisible();
 await expect(page.getByRole('button',{name:'Start SDLC run',exact:true})).toBeDisabled();
 await expect(page.getByLabel('Priority for Ready task',{exact:true})).toBeVisible();
 await expect(page.getByText('Merged task',{exact:true})).not.toBeVisible();
 await page.getByText('Completed / Merged (1)',{exact:true}).click();
 await expect(page.getByText('Merged ✓',{exact:true})).toBeVisible();
 expect(handoffs).toBe(0);
 await page.getByRole('checkbox',{name:/I authorize paid planning for this approved ticket/}).check();
 await page.getByRole('button',{name:'Start SDLC run',exact:true}).click();
 expect(handoffs).toBe(1);
});
test('backlog and board show the same dependency and priority projection',async({page})=>{
 await setup(page);
 const ticket={id:'badge-ticket',repository:'example/task-tracker-pilot',state:'draft',revision:2,draft:{title:'Dependent change',requirement:'Preserve retrieval behavior',acceptance_criteria:['Returns HTTP 200'],out_of_scope:'',constraints:'',dependencies:'',questions:[],blocked_by:[]},delivery:{priority:'high',sequence:30,status:'blocked',group:'blocked',blockers:['Prerequisite v2: awaiting confirmed merge']}};
 await page.route('**/v1/backlog',r=>r.fulfill({json:{items:[ticket],jobs:[],sessions:[],publish_capability:{}}}));
 await page.route('**/v1/board?*',r=>r.fulfill({json:{runs:[],items:[ticket]}}));
 await page.getByRole('button',{name:'Backlog',exact:true}).click();
 await expect(page.getByRole('navigation',{name:'Backlog items'})).toContainText('high priority');
 await expect(page.getByRole('navigation',{name:'Backlog items'})).toContainText('Blocked by Prerequisite v2');
 await expect(page.getByText('SIMULATION MODE',{exact:true})).toHaveCount(0);
 await page.getByRole('button',{name:'Delivery Board',exact:true}).click();
 const card=page.locator('.board-card').filter({hasText:'Dependent change'});
 await expect(card).toContainText('high priority');await expect(card).toContainText('Blocked by Prerequisite v2');
});
test('compact epic details preserve edits across tabs and expose errors',async({page})=>{
 await setup(page);await page.getByRole('button',{name:'Load sample epic (no cost)',exact:true}).click();
 await expect(page.getByLabel('Ticket T1 title',{exact:true})).not.toBeVisible();
 await expect(page.getByRole('button',{name:'Review / edit risk 1',exact:true})).toBeVisible();
 await expect(page.getByLabel('Risk 1 mitigation',{exact:true})).not.toBeVisible();
 await page.getByRole('button',{name:'Review / edit ticket T1',exact:true}).click();
 await page.getByLabel('Ticket T1 title',{exact:true}).fill('Unsaved title remains');
 await page.getByRole('tab',{name:/Execution queue/}).click();
 await expect(page.getByRole('region',{name:'Execution queue',exact:true})).toBeVisible();
 await page.getByRole('tab',{name:'Epic planning',exact:true}).click();
 await expect(page.getByLabel('Ticket T1 title',{exact:true})).toHaveValue('Unsaved title remains');
 await page.getByRole('button',{name:'Review / edit ticket T2',exact:true}).click();
 await expect(page.getByLabel('Ticket T1 title',{exact:true})).not.toBeVisible();
 await page.getByRole('button',{name:'Create epic',exact:true}).click();
 await page.route('**/v1/epics/e1/commands',r=>r.fulfill({status:409,json:{detail:'Review the unresolved ticket details'}}));
 await page.getByRole('button',{name:'Save epic revision',exact:true}).click();
 await expect(page.getByRole('alert')).toContainText('Review the unresolved ticket details');
 await expect(page.getByLabel('Ticket T1 title',{exact:true})).toBeVisible();
 await expect(page.getByLabel('Risk 1 mitigation',{exact:true})).toBeVisible();
 await expect(page.getByLabel('Epic constraints',{exact:true})).toBeVisible();
 await page.getByRole('tab',{name:'Epic planning',exact:true}).focus();await page.keyboard.press('ArrowRight');
 await expect(page.getByRole('tab',{name:/Execution queue/})).toBeFocused();
 expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
});

test('epic separates readable stories, dependencies and risks without opening editors',async({page})=>{
 await setup(page);await page.getByRole('button',{name:'Load sample epic (no cost)',exact:true}).click();
 const stories=page.getByRole('region',{name:'Epic stories',exact:true});
 const risks=page.getByRole('region',{name:'Epic risks',exact:true});
 await expect(stories.getByRole('heading',{name:'Stories (3)',exact:true})).toBeVisible();
 await stories.getByText('Acceptance criteria (2)',{exact:true}).first().click();
 await expect(stories.getByText('GET /tasks/{id} returns the stored task with HTTP 200',{exact:true})).toBeVisible();
 await expect(page.getByLabel('Ticket T1 title',{exact:true})).not.toBeVisible();
 await page.getByRole('navigation',{name:'Epic sections',exact:true}).getByRole('link',{name:'Risks (2)',exact:true}).click();
 await expect(risks).toContainText('Preserve existing lock and identity invariants');
 await expect(risks).toContainText('Independent test author');
 await expect(page.getByLabel('Risk 1 mitigation',{exact:true})).not.toBeVisible();
 await page.getByRole('navigation',{name:'Epic sections',exact:true}).getByRole('link',{name:'Dependencies',exact:true}).click();
 await expect(page.getByRole('region',{name:'Epic dependencies',exact:true})).toContainText('Wave 3');
 expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
});

test('1-click goal save and generate, auto-load AI proposal, interactive waves and auto-plan queue copy',async({page})=>{
 let planMode='auto_when_clear';
 let pollCount=0;
 let epics:any[]=[];
 const generatedProposal={
  questions:[],
  rationale:'Split read and rename cleanly.',
  tickets:[
   {key:'T1',priority:'high',sequence:10,size:'S',likely_files:['src/api.py'],duplicate_notes:'None',blocked_by:[],draft:{title:'Read task',requirement:'Return single task JSON',acceptance_criteria:['GET returns HTTP 200'],out_of_scope:'',dependencies:'',constraints:'',questions:[],blocked_by:[]}},
   {key:'T2',priority:'medium',sequence:20,size:'M',likely_files:['src/store.py'],duplicate_notes:'None',blocked_by:[{key:'T1',reason:'Uses read contract'}],draft:{title:'Rename task',requirement:'Validate title length',acceptance_criteria:['PATCH returns HTTP 200'],out_of_scope:'',dependencies:'',constraints:'',questions:[],blocked_by:[]}}
  ],
  risks:[{failure:'Concurrent rename race',mitigation:'Hold store lock',verification:'Run concurrency tests',owner:'Engineer',severity:'high',affects:['T2']}]
 };
 const queue=[
  {id:'t1',title:'Read task',revision:1,priority:'high',sequence:10,status:'merged',group:'completed',blockers:[],schedule_revision:0},
  {id:'t2',title:'Rename task',revision:1,priority:'medium',sequence:20,status:'ready_to_start',group:'ready',blockers:[],next_up:true,can_start:true,schedule_revision:0}
 ];
 await page.route('**/v1/**',async(r:any)=>{
  const path=new URL(r.request().url()).pathname,post=r.request().method()==='POST';
  const body=post?r.request().postDataJSON():null;
  if(path==='/v1/epics'&&!post){
   if(epics.length===1&&pollCount++>=1){
    epics=[{...epics[0],revision:3,state:'draft',generated:true,operation:{id:'j1',status:'completed',message:'Proposal ready'},items:['t1','t2'],proposal:generatedProposal}];
   }
   return r.fulfill({json:{epics,queue,plan_approval_mode:planMode,delivery_costs:{
    t1:{attempts:3,priced:2,estimated_usd:2.5},t2:{attempts:1,priced:1,estimated_usd:1.25},
   }}});
  }
  if(path==='/v1/epics'&&post){epics=[{id:'e-auto',goal:body,proposal:{questions:[],tickets:[],risks:[],rationale:''},revision:1,state:'draft',rounds:0,items:[]}];return r.fulfill({status:201,json:epics[0]});}
  if(path==='/v1/epics/e-auto/generate'){epics=[{...epics[0],revision:2,state:'drafting',generated:true,operation:{id:'j1',status:'pending',message:'Running'}}];return r.fulfill({status:202,json:{id:'j1'}});}
  return r.fulfill({json:path.endsWith('/health')?{status:'ok'}:path.endsWith('/status')?{ready:true}:[]});
 });
 await page.goto('/');await page.getByRole('button',{name:'Epics & Queue',exact:true}).click();
 await page.getByLabel('Epic title',{exact:true}).fill('One click epic');
 await page.getByLabel('Business outcome',{exact:true}).fill('Create goal and queue AI generation immediately.');
 await page.getByLabel('Success criteria (one per line)',{exact:true}).fill('Tasks can be read and renamed');
 await page.getByRole('radio',{name:/Plan with AI/}).check();
 await page.getByRole('checkbox',{name:/I authorize creating this epic and running one paid epic planning call/}).check();
 await page.getByRole('button',{name:'Save Goal & Generate AI Proposal',exact:true}).click();
 await page.getByRole('button',{name:'Refresh epics',exact:true}).click();
 await expect(page.getByText('Latest AI proposal loaded.')).toBeVisible();
 await expect(page.getByText('Size S',{exact:true})).toBeVisible();
 await expect(page.locator('code.file-chip',{hasText:'src/api.py'})).toBeVisible();
 await expect(page.getByText('Affects T2',{exact:true})).toBeVisible();
 await expect(page.getByLabel('Epic delivery progress')).toContainText('1/2 stories merged');
 await expect(page.getByLabel('Delivery cost summary')).toContainText('4 attempts · Partial estimate $3.7500 (3 priced)');
 await expect(page.getByRole('region',{name:'Story delivery'})).toContainText('1 attempt · Estimated $1.2500');
 await page.getByRole('button',{name:/T2 · Rename task/}).click();
 await expect(page.getByLabel('Ticket T2 title',{exact:true})).toBeVisible();
 await page.locator('#ticket-editor-T2').getByText('Edit ticket details',{exact:true}).click();
 await expect(page.getByLabel('Ticket T2 size',{exact:true})).toBeVisible();
 await page.getByRole('tab',{name:/Execution queue/}).click();
 await expect(page.getByText(/Clear plans \(0 blocking questions\) auto-approve/)).toBeVisible();
});

test('1-click partial failure keeps epic selected and failed AI jobs surface error cleanly',async({page})=>{
 let epics:any[]=[];
 let nextPollFailed=false;
 await page.route('**/v1/**',async(r:any)=>{
  const path=new URL(r.request().url()).pathname,post=r.request().method()==='POST';
  const body=post?r.request().postDataJSON():null;
  if(path==='/v1/epics'&&!post){
   if(nextPollFailed&&epics.length===1){
    epics=[{...epics[0],revision:3,state:'draft',generated:true,operation:{id:'j-fail',status:'failed',message:'Model timeout'},last_error:'Model timeout',rejected_plans:[{job_id:'prior',tokens:456,estimated_usd:[0.01,0.02]}]}];
   }
   return r.fulfill({json:{epics,queue:[],plan_approval_mode:'manual'}});
  }
  if(path==='/v1/epics'&&post){
   epics=[{id:'e-partial',goal:body,proposal:{questions:[],tickets:[],risks:[],rationale:''},revision:1,state:'draft',rounds:0,items:[]}];
   return r.fulfill({status:201,json:epics[0]});
  }
  if(path==='/v1/epics/e-partial/generate'){
   return r.fulfill({status:503,json:{detail:'Planner unavailable'}});
  }
  if(path==='/v1/epics/e-partial/commands'&&body?.action==='edit'){
   // Server returns rev 2 while epics[] list still holds stale rev 1 on purpose
   return r.fulfill({json:{...epics[0],goal:body.goal,proposal:body.proposal,revision:2,state:'draft'}});
  }
  return r.fulfill({json:path.endsWith('/health')?{status:'ok'}:path.endsWith('/status')?{ready:true}:[]});
 });
 await page.goto('/');await page.getByRole('button',{name:'Epics & Queue',exact:true}).click();
 await page.getByRole('button',{name:'Load sample epic (no cost)',exact:true}).click();
 await expect(page.locator('.epic-ticket .badge',{hasText:'Size S'}).first()).toBeVisible();
 await expect(page.locator('code.file-chip',{hasText:'src/task_tracker/api.py'}).first()).toBeVisible();
 await expect(page.getByText('Affects T2, T3',{exact:true})).toBeVisible();
 await page.getByRole('radio',{name:/Plan with AI/}).check();
 await page.getByRole('checkbox',{name:/I authorize creating this epic and running one paid epic planning call/}).check();
 await page.getByRole('button',{name:'Save Goal & Generate AI Proposal',exact:true}).click();
 await expect(page.getByRole('alert')).toContainText('Planner unavailable');
 await expect(page.getByRole('button',{name:'Save epic revision',exact:true})).toBeVisible();
 await expect(page.getByText('draft · revision 1',{exact:true})).toBeVisible();

 // Saving revision bumps to rev 2; stale list poll (rev 1) must not revert or show stale banner
 await page.getByRole('button',{name:'Save epic revision',exact:true}).click();
 await expect(page.getByText('draft · revision 2',{exact:true})).toBeVisible();
 await expect(page.getByText('A newer revision is available.')).toHaveCount(0);

 // Failed AI job poll (rev 3) auto-loads the error without a misleading success message
 nextPollFailed=true;
 await page.getByRole('button',{name:'Refresh epics',exact:true}).click();
 await expect(page.getByRole('alert')).toContainText('Model timeout');
 await expect(page.getByText(/Rejected planning response/)).toContainText('456 tokens');
 await expect(page.getByText('Latest AI proposal loaded.')).toHaveCount(0);
});
test('execution queue highlights completed backlog and pending epics',async({page})=>{
 const pendingEpic={id:'e-pending',goal:{title:'Search tasks fast',outcome:'Find tasks quickly',success_criteria:['GET matches'],out_of_scope:'',constraints:''},proposal:{questions:[],tickets:[{key:'T1',draft:{title:'Search endpoint',requirement:'Search tasks',acceptance_criteria:['HTTP 200'],out_of_scope:'',constraints:'',dependencies:'',questions:[],blocked_by:[]},priority:'high',sequence:10,size:'S',likely_files:[],blocked_by:[],duplicate_notes:''}],risks:[],rationale:''},revision:2,state:'ready_for_approval',rounds:1,items:[]};
 const mergedQueueItem={id:'q1',title:'[Pilot 01] List tasks',status:'merged',group:'completed',revision:2,schedule_revision:1,priority:'high',sequence:10,blockers:[]};
 await page.route('**/v1/**',(r:any)=>{
  const path=new URL(r.request().url()).pathname;
  if(path==='/v1/epics')return r.fulfill({json:{epics:[pendingEpic],queue:[mergedQueueItem],plan_approval_mode:'manual'}});
  return r.fulfill({json:path.endsWith('/health')?{status:'ok'}:path.endsWith('/status')?{ready:true}:[]});
 });
 await page.goto('/');await page.getByRole('button',{name:'Epics & Queue',exact:true}).click();
 await page.getByRole('tab',{name:'Execution queue (1)',exact:true}).click();
 const queue=page.getByRole('region',{name:'Execution queue'});
 await expect(queue.getByRole('status')).toContainText('All 1 queued ticket is merged or completed.');
 const pendingSection=queue.getByRole('region',{name:'Pending epics awaiting ticket creation'});
 await expect(pendingSection).toContainText('Search tasks fast');
 await pendingSection.getByRole('button',{name:'Open epic to approve & create tickets →'}).click();
 await expect(page.getByRole('tab',{name:'Epic planning'})).toHaveAttribute('aria-selected','true');
 await expect(page.getByText('ready for approval · revision 2',{exact:true})).toBeVisible();
});
test('epic section jump links preserve #epics hash and primary CTA follows gate state',async({page})=>{
 const epic={id:'e-nav',goal:{title:'Search UI',outcome:'Polish navigation and CTA emphasis',success_criteria:['Hash stays #epics'],out_of_scope:'',constraints:''},proposal:{questions:[],tickets:[{key:'T1',draft:{title:'Sticky rail',requirement:'Keep epic list sticky',acceptance_criteria:['Scroll stays clean'],out_of_scope:'',constraints:'',dependencies:'',questions:[],blocked_by:[]},priority:'medium',sequence:10,size:'S',likely_files:[],blocked_by:[],duplicate_notes:''}],risks:[],rationale:''},revision:1,state:'draft',rounds:0,items:[]};
 await page.route('**/v1/**',(r:any)=>{
  const path=new URL(r.request().url()).pathname;
  if(path==='/v1/epics')return r.fulfill({json:{epics:[epic],queue:[],plan_approval_mode:'manual'}});
  return r.fulfill({json:path.endsWith('/health')?{status:'ok'}:path.endsWith('/status')?{ready:true}:[]});
 });
 await page.goto('/#epics');
 await page.getByRole('button',{name:/Search UI/}).click();
 await expect(page.getByText('draft · revision 1',{exact:true})).toBeVisible();
 await page.getByRole('navigation',{name:'Epic sections'}).getByRole('link',{name:'Review & approval'}).click();
 await expect.poll(()=>new URL(page.url()).hash).toBe('#epics');
 const saveBtn=page.getByRole('button',{name:'Save epic revision',exact:true});
 const submitBtn=page.getByRole('button',{name:'Submit breakdown for approval',exact:true});
 await expect(saveBtn).not.toHaveClass(/primary/);
 await expect(submitBtn).toHaveClass(/primary/);
 await page.getByLabel('Epic title').fill('Search UI updated');
 await expect(saveBtn).toHaveClass(/primary/);
 await expect(submitBtn).not.toHaveClass(/primary/);
});

test('draft survives workspace navigation and old answers cannot reach a new paid plan',async({page})=>{
 const calls=await setup(page);
 await create(page);
 await page.getByLabel('Clarification answers').fill('Only for the first epic');
 await page.getByRole('button',{name:'New epic',exact:true}).click();
 await page.getByRole('button',{name:'Discard edits & switch'}).click();
 const title=page.getByLabel('Epic title');
 await title.fill('Search pagination');
 await page.getByLabel('Business outcome').fill('Browse matching tasks in pages');
 const criteria=page.getByLabel('Success criteria (one per line)');
 await criteria.fill('Keep search results ordered');
 await criteria.press('Enter');
 await criteria.pressSequentially('Preserve counts');
 await expect(criteria).toHaveValue('Keep search results ordered\nPreserve counts');
 await page.getByRole('radio',{name:/Plan with AI/}).check();
 const consent=page.getByRole('checkbox',{name:/I authorize creating/});
 await consent.check();
 await page.getByRole('button',{name:'Backlog',exact:true}).click();
 await page.getByRole('button',{name:'Epics & Queue',exact:true}).click();
 await expect(title).toHaveValue('Search pagination');
 await expect(consent).not.toBeChecked();
 await expect(page.getByRole('button',{name:'Create epic',exact:true})).toHaveCount(0);
 await consent.check();
 await page.getByRole('button',{name:'Save Goal & Generate AI Proposal'}).click();
 await expect.poll(()=>calls.find(call=>call.paid_acknowledged)?.answer).toBe('');
});

test('lost epic create response reuses save key after reload without authorizing AI',async({page})=>{
 const keys:string[]=[];
 await page.route('**/v1/**',async r=>{
  const req=r.request(),path=new URL(req.url()).pathname;
  if(req.method()==='POST'){
   expect(path).toBe('/v1/epics');
   keys.push(req.headers()['idempotency-key']);
   return r.abort();
  }
  return r.fulfill({json:path==='/v1/epics'?{epics:[],queue:[]}:path.endsWith('/status')?{ready:true}:[]});
 });
 await page.goto('/#epics');
 for(let n=1;n<=2;n++){
  await page.getByLabel('Epic title',{exact:true}).fill('Try again');
  await page.getByLabel('Business outcome',{exact:true}).fill('One draft survives transport loss.');
  await page.getByLabel('Success criteria (one per line)',{exact:true}).fill('Only one draft');
  await page.getByRole('button',{name:'Create epic',exact:true}).click();
  await expect.poll(()=>keys.length).toBe(n);
  if(n===1)await page.reload();
 }
 expect(keys[0]).toBeTruthy();
 expect(keys[1]).toBe(keys[0]);
});

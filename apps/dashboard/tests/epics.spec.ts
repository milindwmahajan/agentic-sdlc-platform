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
 expect(calls.at(-1).proposal.tickets).toHaveLength(3);
 expect(calls.some((c:any)=>c.paid_acknowledged||c.action==='approve')).toBe(false);
 expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
});
test('lifecycle navigation remains ordered and journey links navigate',async({page})=>{
 await setup(page);
 const names=await page.getByRole('navigation',{name:'Main navigation',exact:true}).getByRole('button').allTextContents();
 expect(names.slice(0,3)).toEqual(['Epics & Queue','Backlog','Ticket intake']);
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

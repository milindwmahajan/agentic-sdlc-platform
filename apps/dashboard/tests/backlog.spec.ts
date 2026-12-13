import {test,expect} from './fixtures';
const empty={title:'',requirement:'',acceptance_criteria:[],out_of_scope:'',dependencies:'',constraints:'',questions:[]};
async function fixture(page:any){
 let items:any[]=[];let jobs:any[]=[];const requests:any[]=[];
 function view(i:any){return {...i,readiness:{ready:!!i.draft.requirement&&i.draft.acceptance_criteria.length>0&&!i.draft.questions.length,status:i.draft.questions.length?'Needs Clarification':'Ready',reasons:i.draft.questions.length?['Resolve all business questions before approval']:[]}};}
 await page.route('**/v1/**',(r:any)=>{
  const p=new URL(r.request().url()).pathname;const post=r.request().method()==='POST';const b=post?r.request().postDataJSON():null;
  if(p==='/v1/backlog'&&!post)return r.fulfill({json:{items:items.map(view),jobs,sessions:[],publish_capability:{status:'not_verified',message:'Issues: write required; direct handoff works without it.'}}});
  if(p==='/v1/backlog'&&post){items=[{id:'one',revision:1,state:b.questions.length?'needs_clarification':'draft',draft:b,approved_revision:null},...items];return r.fulfill({status:201,json:view(items[0])});}
  if(p.endsWith('/commands')&&p.includes('backlog')){let i=items[0];if(b.action==='edit'){i={...i,draft:b.draft,revision:i.revision+1,state:b.draft.questions.length?'needs_clarification':'draft',approved_revision:null};}else if(b.action==='ready'){i={...i,state:'ready_for_approval'};}else if(b.action==='approve'){i={...i,state:'approved',approved_revision:i.revision};}else i={...i,state:'archived'};items[0]=i;requests.push(b);return r.fulfill({json:view(i)});}
  if(p.endsWith('/handoff')){requests.push(b);items[0]={...items[0],state:'sent_to_sdlc',run_id:'ticket-direct'};return r.fulfill({status:202,json:{id:'ticket-direct',outcome:'queued'}});}
  if(p.endsWith('/publish')){jobs=[{id:'publish-one-1',kind:'publish',status:'forbidden',result:{message:'GitHub denied publication (403). Check Issues: write. Approved ticket preserved.'}}];return r.fulfill({status:202,json:{id:'publish-one-1'}});}
  if(p==='/v1/backlog/ai'){requests.push(b);jobs=[{id:'ai-one',kind:'ai',status:'completed',result:{message:'Drafts require review'}}];items=[{id:'one',revision:1,state:'needs_clarification',approved_revision:null,session_id:'s1',draft:{...empty,title:'Filter tasks',requirement:'Filter by status',acceptance_criteria:['Only matching tasks returned'],questions:['Which statuses are allowed?']}}];return r.fulfill({status:202,json:{id:'ai-one',session_id:'s1'}});}
  return r.fulfill({json:p.endsWith('/health')?{status:'ok'}:p.endsWith('/status')?{ready:true}:[]});
 });
 await page.goto('/');await page.getByRole('button',{name:'Backlog',exact:true}).click();return requests;
}
async function write(page:any){await page.getByLabel('Ticket title',{exact:true}).fill('Filter tasks');await page.getByLabel('Backlog requirement',{exact:true}).fill('Filter tasks by status');await page.getByLabel('Backlog acceptance criteria',{exact:true}).fill('Only matching tasks returned\nReject invalid status with HTTP 422');await page.getByRole('button',{name:'Save draft',exact:true}).click();}
async function approve(page:any){await page.getByRole('button',{name:'Submit for ticket approval',exact:true}).click();await page.getByRole('button',{name:'Approve ticket revision',exact:true}).click();}
test('manual authoring edit approval and direct handoff are separate',async({page})=>{
 const calls=await fixture(page);await write(page);await expect(page.getByRole('button',{name:'Start SDLC run from approved ticket'})).toBeDisabled();await approve(page);
 await page.getByLabel('Ticket title',{exact:true}).fill('Filter tasks safely');await expect(page.getByRole('button',{name:'Start SDLC run from approved ticket'})).toBeDisabled();await page.getByRole('button',{name:'Save draft',exact:true}).click();await expect(page.getByText(/Ticket revision 2 · draft/)).toBeVisible();await approve(page);await page.getByRole('button',{name:'Start SDLC run from approved ticket'}).click();await expect(page.getByRole('status')).toContainText('Plan approval follows the repository policy; merging remains manual');expect(calls.at(-1)).toMatchObject({approved_revision:2,expected_plan_approval_mode:"manual"});
});
test('403 publication preserves approved ticket and allows direct handoff',async({page})=>{
 await fixture(page);await write(page);await approve(page);await page.getByRole('button',{name:'Publish approved ticket to GitHub'}).click();await expect(page.getByText(/GitHub denied publication \(403\)/)).toBeVisible();await expect(page.getByRole('button',{name:'Start SDLC run from approved ticket'})).toBeEnabled();await page.getByRole('button',{name:'Start SDLC run from approved ticket'}).click();await expect(page.getByText('SDLC run: ticket-direct',{exact:true})).toBeVisible();
});
test('AI clarification requires paid acknowledgement and human resolution',async({page})=>{
 await fixture(page);await page.getByText('AI Backlog Architect (optional paid drafting)',{exact:true}).click();await page.getByLabel('Product idea',{exact:true}).fill('Let users filter their task list');await expect(page.getByRole('button',{name:'Generate AI drafts'})).toBeDisabled();await page.getByRole('checkbox',{name:/I authorize one paid drafting call/}).check();await page.getByRole('button',{name:'Generate AI drafts'}).click();await page.getByRole('button',{name:'Filter tasks · needs clarification · v1'}).click();await expect(page.getByRole('button',{name:'Submit for ticket approval'})).toBeDisabled();await page.getByLabel('Backlog requirement',{exact:true}).fill('Allow todo and done status filters only');await page.getByLabel('Business questions',{exact:true}).fill('');await page.getByRole('button',{name:'Save draft',exact:true}).click();await approve(page);await expect(page.getByRole('button',{name:'Start SDLC run from approved ticket'})).toBeEnabled();
});
test('backlog workspace remains usable on mobile',async({page})=>{
 await page.setViewportSize({width:390,height:844});await fixture(page);await write(page);expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy();
});
test('backlog ticket list highlights selection, filters, and toggles visibility',async({page})=>{
 await fixture(page);
 await write(page);
 const nav=page.getByRole('navigation',{name:'Backlog items'});
 const firstItem=nav.getByRole('button',{name:'Filter tasks · draft · v1'});
 await firstItem.click();
 await expect(firstItem).toHaveAttribute('aria-current','true');
 await page.getByRole('button',{name:'Hide tickets (1)'}).click();
 await expect(nav).toBeHidden();
 expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy();
 await page.getByRole('button',{name:'Show tickets (1)'}).click();
 await expect(nav).toBeVisible();
 await page.getByRole('searchbox',{name:'Search backlog tickets'}).fill('missing-ticket');
 await expect(nav.getByText('No tickets match')).toBeVisible();
});
test('reordered JSONB keys after Save draft do not falsely trigger Unsaved changes',async({page})=>{
 const depDraft={title:'Rename task',requirement:'Rename safely',acceptance_criteria:['HTTP 200'],out_of_scope:'',dependencies:'',constraints:'',questions:[],blocked_by:[{item_id:'dep-1',revision:2,reason:'Requires retrieval'}]};
 const baseItem={id:'p3',revision:2,state:'sent_to_sdlc',draft:{...depDraft,blocked_by:[{reason:'Requires retrieval',item_id:'dep-1',revision:2}]},approved_revision:2,readiness:{ready:true,status:'Ready',reasons:[]}};
 let current=baseItem;
 await page.route('**/v1/**',(r:any)=>{
  const p=new URL(r.request().url()).pathname,post=r.request().method()==='POST';
  if(p==='/v1/backlog'&&!post)return r.fulfill({json:{items:[current],jobs:[],sessions:[],publish_capability:{status:'not_verified',message:''}}});
  if(p==='/v1/backlog/p3/commands'&&post){
   const b=r.request().postDataJSON();
   if(b.action==='edit'){
    // POST response uses Pydantic key order while subsequent GET mimics PostgreSQL JSONB key order
    const postDraft={...b.draft,blocked_by:[{item_id:'dep-1',revision:2,reason:'Requires retrieval'}]};
    const getDraft={...b.draft,blocked_by:[{reason:'Requires retrieval',item_id:'dep-1',revision:2}]};
    current={...current,revision:3,state:'draft',approved_revision:null,draft:getDraft};
    return r.fulfill({json:{...current,draft:postDraft}});
   }
  }
  return r.fulfill({json:p.endsWith('/health')?{status:'ok'}:p.endsWith('/status')?{ready:true}:[]});
 });
 await page.goto('/');await page.getByRole('button',{name:'Backlog',exact:true}).click();
 await page.getByRole('button',{name:/Rename task · sent to sdlc · v2/}).click();
 await page.getByRole('button',{name:'Save draft',exact:true}).click();
 await expect(page.getByText(/Ticket revision 3 · draft/)).toBeVisible();
 await expect(page.getByText('Unsaved changes: save before approval or handoff.')).toHaveCount(0);
 await expect(page.getByRole('button',{name:'Submit for ticket approval',exact:true})).toBeEnabled();
});
test('backlog surfaces pending epics, status filter, and 1-click stale dependency pin update',async({page})=>{
 let items=[
  {id:'p3',revision:7,state:'sent_to_sdlc',approved_revision:7,delivery:{status:'merged',group:'completed',priority:'medium',sequence:30,blockers:[],revision:7},readiness:{ready:true,status:'Ready',reasons:[]},draft:{title:'[Pilot 03] Rename task',requirement:'Rename safely',acceptance_criteria:['HTTP 200'],out_of_scope:'',dependencies:'',constraints:'',questions:[],blocked_by:[]}},
  {id:'p4',revision:2,state:'draft',approved_revision:null,readiness:{ready:false,status:'Needs attention',reasons:['Dependency revision changed or unavailable']},draft:{title:'[Pilot 04] Delete task',requirement:'Delete safely',acceptance_criteria:['HTTP 204'],out_of_scope:'',dependencies:'',constraints:'',questions:[],blocked_by:[{item_id:'p3',revision:2,reason:'Requires rename contract'}]}},
 ];
 const epicTicket=(key:string,title:string)=>({key,draft:{title,requirement:'Search tasks by title',acceptance_criteria:['HTTP 200'],out_of_scope:'',constraints:'',dependencies:'',questions:[],blocked_by:[]},priority:'high',sequence:10,size:'S',likely_files:[],blocked_by:[],duplicate_notes:''});
 const epics=[{id:'e-pending',state:'ready_for_approval',revision:2,rounds:1,items:[],goal:{title:'Search tasks fast',outcome:'',success_criteria:[],out_of_scope:'',constraints:''},proposal:{tickets:[epicTicket('T1','Search endpoint'),epicTicket('T2','Filter tests')],questions:[],risks:[],rationale:''}}];
 await page.route('**/v1/**',(r:any)=>{
  const p=new URL(r.request().url()).pathname,post=r.request().method()==='POST';
  if(p==='/v1/backlog'&&!post)return r.fulfill({json:{items,jobs:[],sessions:[],publish_capability:{status:'not_verified',message:''}}});
  if(p==='/v1/epics'&&!post)return r.fulfill({json:{epics,queue:[]}});
  if(p==='/v1/backlog/p4/commands'&&post){
   const b=r.request().postDataJSON();
   const updated={...items[1],revision:3,readiness:{ready:true,status:'Ready',reasons:[]},draft:b.draft};
   items=[items[0],updated];
   return r.fulfill({json:updated});
  }
  return r.fulfill({json:p.endsWith('/health')?{status:'ok'}:p.endsWith('/status')?{ready:true}:[]});
 });
 await page.goto('/');await page.getByRole('button',{name:'Backlog',exact:true}).click();
 const callout=page.getByRole('region',{name:'Pending epics awaiting tickets'});
 await expect(callout).toContainText('Search tasks fast');
 await expect(page.getByText('1 pending · 1 merged · 0 closed')).toBeVisible();
 const list=page.getByRole('navigation',{name:'Backlog items'});
 await page.getByLabel('Filter backlog by status').selectOption('pending');
 await expect(list.getByRole('button',{name:/Pilot 04/})).toBeVisible();
 await expect(list.getByRole('button',{name:/Pilot 03/})).toHaveCount(0);
 await page.getByLabel('Filter backlog by status').selectOption('completed');
 await expect(list.getByRole('button',{name:/Pilot 03/})).toBeVisible();
 await expect(list.getByRole('button',{name:/Pilot 04/})).toHaveCount(0);
 await page.getByLabel('Filter backlog by status').selectOption('all');
 await list.getByRole('button',{name:/Pilot 04/}).click();
 await page.getByText('Structured dependencies (confirmed merge required)').click();
 await expect(page.getByText('Pinned v2 → current v7')).toBeVisible();
 await page.getByRole('button',{name:'Update to v7',exact:true}).click();
 await expect(page.getByText('Pinned v2 → current v7')).toHaveCount(0);
 const req=page.waitForRequest(r=>r.url().endsWith('/v1/backlog/p4/commands'));
 await page.getByRole('button',{name:'Save draft',exact:true}).click();
 expect((await req).postDataJSON().draft.blocked_by[0].revision).toBe(7);
 await callout.getByRole('button',{name:'Review & approve in Epics →'}).click();
 await expect(page.getByRole('heading',{name:'Epic planning',exact:true})).toBeVisible();
 await expect(page.getByText('ready for approval · revision 2',{exact:true})).toBeVisible();
});

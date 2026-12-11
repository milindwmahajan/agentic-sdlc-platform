import {test,expect} from './fixtures';
const body='## Requirement\nFilter tasks by status.\n## Acceptance Criteria\n- Return matching tasks.';
const ready={external_id:'7',key:'#7',title:'Filter task status',body,labels:['ready-for-ai'],content_digest:'a'.repeat(64),acceptance_criteria:['Return matching tasks.'],readiness:{ready:true,status:'Ready',reasons:[]}};
async function setup(page:any,issues:any[]=[ready]){
 const calls:any[]=[];let config={revision:0,mode:'manual_only',trigger_label:'ready-for-ai',poll_interval:60,template:body,watcher:{healthy:true,message:'Manual intake only'}};
 await page.route('**/v1/**',(route:any)=>{
  const p=new URL(route.request().url()).pathname;
  if(p==='/v1/tickets/config'){
   if(route.request().method()==='POST'){calls.push(route.request().postDataJSON());config={...config,...calls.at(-1),revision:1};}
   return route.fulfill({json:config});
  }
  if(p==='/v1/tickets/intakes')return route.fulfill({json:[]});
  if(p==='/v1/tickets/github/issues')return route.fulfill({json:{issues}});
  if(p==='/v1/tickets/github/start'){calls.push(route.request().postDataJSON());return route.fulfill({status:202,json:{id:'ticket-test',outcome:'queued'}});}
  return route.fulfill({json:p.endsWith('/health')?{status:'ok'}:p.endsWith('/status')?{ready:true}:[]});
 });
 await page.goto('/');await page.getByRole('button',{name:'Ticket intake',exact:true}).click();return calls;
}
test('picker selects exact ready ticket version before starting',async({page})=>{
 const calls=await setup(page);await page.getByRole('button',{name:'Browse Open Issues'}).click();await page.getByRole('button',{name:'Select #7',exact:true}).click();
 await page.getByRole('button',{name:'Start planning for selected ticket'}).click();expect(calls).toEqual([{number:7,content_digest:'a'.repeat(64)}]);await expect(page.getByRole('status')).toContainText('implementation requires plan approval');
});
test('readiness helper blocks tickets without acceptance criteria',async({page})=>{
 await setup(page,[{...ready,readiness:{ready:false,status:'Needs Acceptance Criteria',reasons:['Add an explicit list under ## Acceptance Criteria']}}]);
 await page.getByRole('button',{name:'Browse Open Issues'}).click();await page.getByRole('button',{name:'Select #7'}).click();await expect(page.getByRole('button',{name:'Start planning for selected ticket'})).toBeDisabled();
 await expect(page.getByText('Add an explicit list under ## Acceptance Criteria',{exact:true})).toBeVisible();await page.getByText('Ticket Readiness helper and template',{exact:true}).click();await expect(page.getByLabel('Markdown ticket template')).toHaveValue(body);
});
test('empty issues and permission errors are actionable',async({page})=>{
 await setup(page,[]);await page.getByRole('button',{name:'Browse Open Issues'}).click();await expect(page.getByText(/No open GitHub issues/)).toBeVisible();
 await page.route('**/v1/tickets/github/issues',route=>route.fulfill({status:422,json:{detail:'GitHub GET operation failed (HTTP 403)'}}));await page.getByRole('button',{name:'Browse Open Issues'}).click();await expect(page.getByRole('alert')).toContainText('403');
});
test('automatic intake requires paid planning acknowledgement and fits mobile',async({page})=>{
 const calls=await setup(page);await page.getByLabel('Intake mode',{exact:true}).selectOption('auto_plan_on_ready_label');await expect(page.getByRole('button',{name:'Save intake configuration'})).toBeDisabled();await page.getByRole('checkbox').check();await page.getByLabel('Trigger label',{exact:true}).fill('ai-ready');await page.getByLabel('Poll interval (seconds)',{exact:true}).fill('120');await page.getByRole('button',{name:'Save intake configuration'}).click();expect(calls[0]).toMatchObject({mode:'auto_plan_on_ready_label',trigger_label:'ai-ready',poll_interval:120,expected_revision:0});await expect(page.getByRole('status')).toContainText('manual merge remain required');await page.setViewportSize({width:390,height:844});expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy();
});
test('existing run status prevents a duplicate start',async({page})=>{
 await setup(page,[{...ready,existing_run:{id:'ticket-old',status:'awaiting_plan_approval'}}]);await page.getByRole('button',{name:'Browse Open Issues'}).click();await expect(page.getByText('Existing run: awaiting plan approval',{exact:true})).toBeVisible();await page.getByRole('button',{name:'Select #7'}).click();await expect(page.getByRole('button',{name:'Start planning for selected ticket'})).toBeDisabled();
});

test('external route mismatch and signed delivery guidance are visible',async({page})=>{
 await page.route('**/v1/**',r=>{
  const path=new URL(r.request().url()).pathname;
  const json=path.endsWith('/tickets/config')?{mode:'manual_only',webhook_route:{repository:'other/repo',jira_project:'TASK',linear_team:'team'},webhooks_configured:{jira:true}}:
   path.endsWith('/tickets/deliveries')?[{provider:'jira',key:'TASK-42',received_at:'2026-12-01T12:00:00Z',outcome:'not_ready',detail:'Add an explicit list under ## Acceptance Criteria'}]:path.endsWith('/health')?{status:'ok'}:[];
  return r.fulfill({json});
 });
 await page.goto('/#tickets');
 const panel=page.getByRole('region',{name:'External ticket connections'});
 await expect(panel).toContainText('other/repo');
 await expect(panel).toContainText('active repository differs');
 await expect(panel).toContainText('TASK-42');
 await expect(panel).toContainText('Add an explicit list');
});

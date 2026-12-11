import {test, expect} from './fixtures';
const repo='milindwmahajan/task-tracker-pilot';
function portfolio(){return {
 projects:[{id:'p1',title:'Task delivery',outcome:'Let customers manage their tasks',owner:'Product owner',revision:1,epic_ids:['e1']}],
 epics:[{id:'e1',title:'Reliable task search',repository:repo,outcome:'Find the right task quickly',success_criteria:['Users find matching tasks'],state:'in_progress',planning_state:'materialized',completed:1,total:2,snapshot_digest:'a'.repeat(64),closure_available:true,delivery:{state:'open',revision:0,history:[]},stories:[
 {id:'t1',title:'Search task titles',repository:repo,revision:1,state:'sent_to_sdlc',merged:true,active:false,priority:'high',questions:[],acceptance_criteria:['Matching titles are returned'],dependencies:[],run:{id:'r1',state:'pr_merged'}},
 {id:'t2',title:'Filter archived tasks',repository:repo,revision:2,state:'ready_for_approval',merged:false,active:false,priority:'medium',questions:[],acceptance_criteria:['Archived tasks can be excluded'],dependencies:[{item_id:'t1',reason:'Uses the search endpoint'}],run:null}]}],
 decisions:[{target:'ticket',id:'t2',repository:repo,epic_id:'e1',kind:'approve_ticket',title:'Filter archived tasks'}],standalone_stories:[]};}
async function setup(page:any){
 const data:any=portfolio();const writes:any[]=[];let fail=false;
 await page.route('**/v1/**',async(route:any)=>{
  const path=new URL(route.request().url()).pathname;
  if(path.startsWith('/v1/product-owner')){
   if(route.request().method()==='POST'){
    const body=route.request().postDataJSON();writes.push({path,body});
    if(fail)return route.fulfill({status:409,json:{detail:'Epic or delivery evidence changed; refresh and review again'}});
    if(path.endsWith('/decision')){data.epics[0].state=body.action==='reopen'?'in_progress':body.action==='cancel'?'cancelled':'closed';data.epics[0].delivery={state:body.action==='reopen'?'open':data.epics[0].state,revision:1,history:[{...body,timestamp:new Date().toISOString(),actor:{label:'local-owner'}}]};data.epics[0].snapshot_digest='b'.repeat(64);data.decisions=[];return route.fulfill({json:data.epics[0].delivery});}
    const p={...body,id:'p2',revision:1};data.projects.push(p);return route.fulfill({json:p});
   }
   return route.fulfill({json:data});
  }
  const ticket={id:'t2',repository:repo,revision:2,state:'ready_for_approval',approved_revision:null,draft:{title:'Filter archived tasks',requirement:'Allow customers to exclude archived tasks',acceptance_criteria:['Archived tasks can be excluded'],out_of_scope:'',constraints:'',dependencies:'',questions:[],blocked_by:[]},readiness:{ready:true,status:'Ready',reasons:[]}};
  if(path==='/v1/backlog')return route.fulfill({json:{items:[ticket],jobs:[],sessions:[],publish_capability:{}}});
  if(path==='/v1/backlog/t2')return route.fulfill({json:ticket});
  return route.fulfill({json:path==='/v1/health'?{status:'ok'}:path==='/v1/live/status'?{ready:true}:[]});
 });
 await page.goto('/#product-owner');
 await expect(page.getByRole('heading',{name:'From a goal to an accepted outcome'})).toBeVisible();
 return {data,writes,setFail:(v:boolean)=>{fail=v;}};
}
test('portfolio hierarchy, authoring, search and responsive themes',async({page},info)=>{
 const {writes}=await setup(page);
 await page.locator('.po-epic>summary').click();
 await expect(page.getByRole('button',{name:'Search task titles',exact:true})).toBeVisible();
 await page.getByText('Acceptance criteria & dependencies',{exact:true}).last().click();
 await expect(page.getByText('Depends on Search task titles: Uses the search endpoint')).toBeVisible();
 await page.getByLabel('Find an epic or story').fill('no matching goal');
 await expect(page.getByRole('heading',{name:'No matching epics'})).toBeVisible();
 await page.getByLabel('Find an epic or story').clear();
 await page.locator('.po-epic>summary').click();
 for(const theme of ['light','dark']){
  if(theme==='dark')await page.getByRole('button',{name:'Switch to dark theme',exact:true}).click();
  await page.waitForTimeout(300);
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy();
  await page.screenshot({path:`../../.artifacts/owner-${info.project.name}-${theme}.png`,fullPage:true});
 }
 await page.getByRole('button',{name:'+ New project',exact:true}).click();
 await page.getByLabel('Project title',{exact:true}).fill('Customer experience');
 await page.getByLabel('Business outcome',{exact:true}).fill('Make customer work easier');
 await page.getByLabel('Product owner',{exact:true}).fill('Alex');
 await expect(page.getByRole('checkbox',{name:/Reliable task search/})).toBeDisabled();
 await page.getByRole('button',{name:'Save project',exact:true}).click();
 await expect(page.getByText('Project saved.',{exact:false})).toBeVisible();
 expect(writes[0].body.title).toBe('Customer experience');
});
async function accept(page:any){
 await page.locator('.po-epic>summary').click();
 await page.getByRole('button',{name:'Review epic outcome',exact:true}).click();
 await expect(page.getByRole('button',{name:'Accept and close epic',exact:true})).toBeDisabled();
 await page.getByRole('checkbox',{name:'Users find matching tasks',exact:true}).check();
 await page.getByLabel('Acceptance summary',{exact:true}).fill('The search behavior meets the customer goal.');
 await page.getByLabel('Deferral reason: Filter archived tasks',{exact:true}).fill('Follow up in the next release after customer feedback.');
 await expect(page.getByRole('button',{name:'Accept and close epic',exact:true})).toBeDisabled();
 await page.getByRole('checkbox',{name:'I have reviewed the outcome, evidence and any deferred work.',exact:true}).check();
}
test('closure requires criteria, deferral and confirmation; reopening preserves history',async({page})=>{
 const {writes}=await setup(page);await accept(page);
 await page.getByRole('button',{name:'Accept and close epic',exact:true}).click();
 await expect(page.getByText('Epic closed with your acceptance record.',{exact:false})).toBeVisible();
 expect(writes[0].body.deferred.t2).toContain('next release');
 await page.getByRole('button',{name:'Project hierarchy',exact:true}).click();
 await page.locator('.po-epic>summary').click();
 await page.getByRole('button',{name:'Review epic outcome',exact:true}).click();
 await page.getByText('Decision history',{exact:true}).click();
 await expect(page.getByText('close · local-owner',{exact:true})).toBeVisible();
 await page.getByLabel('Reason for reopening',{exact:true}).fill('Customer wants to resume deferred work.');
 await page.getByRole('checkbox',{name:'I confirm reopening this epic with its existing history preserved.',exact:true}).check();
 await page.getByRole('button',{name:'Reopen epic',exact:true}).click();
 await expect(page.getByText('Epic reopened.',{exact:false})).toBeVisible();
 expect(writes[1].body.action).toBe('reopen');
});
test('stale acceptance fails visibly and requires another review',async({page})=>{
 const {data,setFail}=await setup(page);await accept(page);
 setFail(true);data.epics[0].snapshot_digest='c'.repeat(64);
 await page.getByRole('button',{name:'Accept and close epic',exact:true}).click();
 await expect(page.getByText('Epic or delivery evidence changed; refresh and review again',{exact:true})).toBeVisible();
 await expect(page.getByRole('button',{name:'Accept and close epic',exact:true})).toBeDisabled();
 await page.getByRole('button',{name:'Reload acceptance review',exact:true}).click();
 await expect(page.getByLabel('Acceptance summary',{exact:true})).toHaveValue('');
});

test('decisions open existing review and ongoing work prevents cancellation',async({page})=>{
 const {data}=await setup(page);
 await page.getByRole('button',{name:'Decisions (1)',exact:true}).click();
 await expect(page.getByRole('region',{name:'Decisions inbox'})).toContainText('Filter archived tasks');
 await page.getByRole('button',{name:'Review decision',exact:true}).click();
 await expect(page).toHaveURL(/#backlog$/);
 await expect(page.getByRole('heading',{name:'Product backlog',level:1})).toBeVisible();
 await expect(page.getByLabel('Ticket title',{exact:true})).toHaveValue('Filter archived tasks');
 await page.getByRole('navigation',{name:'Main navigation',exact:true}).getByRole('button',{name:'Product Owner',exact:true}).click();
 data.epics[0].stories[1].active=true;data.epics[0].closure_available=false;
 await page.getByRole('button',{name:'Refresh overview',exact:true}).click();
 await page.locator('.po-epic>summary').click();
 await page.getByRole('button',{name:'Review epic outcome',exact:true}).click();
 await page.getByRole('combobox',{name:/^Decision/}).selectOption('cancel');
 await page.getByLabel('Reason for cancellation',{exact:true}).fill('Customer postponed this capability.');
 await page.getByRole('checkbox',{name:'I confirm cancellation; this does not mark stories as delivered.',exact:true}).check();
 await expect(page.getByRole('button',{name:'Cancel epic',exact:true})).toBeDisabled();
 await expect(page.getByText('Resolve ongoing or unconfirmed work before cancelling this epic.')).toBeVisible();
});

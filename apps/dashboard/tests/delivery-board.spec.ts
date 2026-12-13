import {test,expect} from './fixtures';
const event=(state:string,sequence=1)=>({state,sequence,message:`Recorded ${state} activity`,timestamp:new Date().toISOString()});
const run=(id:string,state:string,extra:Record<string,unknown>={})=>({id,title:`Ticket ${id}`,state,mode:'live',repository:'team/service',cycle:0,requirement:'Example requirement for testing',criteria:[],revision:1,generation:1,budget:10,spent:0,reserved:0,evidence:[],plan:null,candidate:null,events:[event(state)],...extra});
async function open(page:any,state:{runs:any[];items:any[];epics?:any[];epicDetails?:any[];fail?:boolean;planMode?:string}){
 await page.addInitScript(()=>sessionStorage.setItem('sdlc.repository','team/service'));
 await page.route('**/v1/**',async(route:any)=>{
  const path=new URL(route.request().url()).pathname;
  if(path.endsWith('/commands')&&route.request().method()==='POST'){
   const body=route.request().postDataJSON();const current=state.runs.find(r=>r.id===path.split('/')[3]);
   if(body.expected_revision!==current.revision||body.action==='approve_plan'&&body.plan_digest!==current.plan_digest)return route.fulfill({status:409,json:{detail:'Run changed; review the new plan'}});
   current.state=body.action==='approve_plan'?'implementing':'reviewed';current.revision++;current.events.push(event(current.state,current.revision));return route.fulfill({json:{status:'applied'}});
  }
  if(path.endsWith('/handoff')&&route.request().method()==='POST')return route.fulfill({json:{id:'handoff-test'}});
  if(path.endsWith('/retry')&&route.request().method()==='POST'){const queued=run('live-retry-2','queued',{mode:'live',revision:0});state.runs.unshift(queued);return route.fulfill({status:202,json:{id:'live-retry-2'}});}
  if(path==='/v1/runs'&&state.fail)return route.fulfill({status:503,json:{}});
  const data=path==='/v1/board'?{runs:state.runs,items:state.items.map(i=>({repository:'team/service',...i})),epics:state.epics||[],plan_approval_mode:state.planMode||'manual'}:path==='/v1/epics'?{epics:state.epicDetails||[],queue:[],plan_approval_mode:'manual'}:path==='/v1/runs'?state.runs:path.startsWith('/v1/runs/')?state.runs.find(r=>r.id===path.split('/').at(-1)):path==='/v1/backlog'?{items:state.items,jobs:[],sessions:[],publish_capability:{}}:path==='/v1/health'?{status:'ok'}:path==='/v1/live/status'?{ready:true}:[];
  await route.fulfill({json:data||{}});
 });
 await page.goto('/');await page.getByRole('button',{name:'Delivery Board',exact:true}).click();
}
test('board moves cards from recorded states, shows blockers and retains history',async({page})=>{
 const state={runs:[run('one','planning')],items:[]};await open(page,state);
 const board=page.getByRole('region',{name:'Delivery Board',exact:true});
 await expect(board.getByRole('region',{name:'Planning',exact:true})).toContainText('Ticket one');
 state.runs=[run('one','awaiting_plan_approval',{events:[event('planning'),event('awaiting_plan_approval',2)]})];
 await expect(board.getByRole('region',{name:'Awaiting Approval',exact:true})).toContainText('Ticket one');
 await expect(board.locator('[data-run-id="one"]')).toHaveClass(/board-changed/);
 state.runs=[run('one','implementing',{events:[event('planning'),event('awaiting_plan_approval',2),event('implementing',3)]})];
 await expect(board.getByRole('region',{name:'Development',exact:true})).toContainText('Ticket one');
 state.runs=[run('one','needs_attention',{cycle:2,events:[event('implementing'),event('verifying',2),event('needs_attention',3)]})];
 await expect(board.getByRole('region',{name:'Verification & Review',exact:true})).toContainText('Needs attention');
 await board.locator('[data-run-id="one"]').click();
 const history=board.getByRole('region',{name:'Ticket transition history'});
 await expect(history).toContainText('Recorded verifying activity');
 await expect(history.getByRole('button',{name:'Open run, approvals & evidence'})).toBeVisible();
 await expect(board.getByRole('region',{name:'Done · Merged',exact:true})).not.toContainText('Ticket one');
 state.runs=[run('one','pr_merged',{events:[event('verifying'),event('pr_merged',2)]})];
 await expect(board.getByRole('region',{name:'Done · Merged',exact:true})).toContainText('Ticket one');
 await expect.poll(()=>board.locator('.delivery-board').evaluate(el=>el.scrollLeft)).toBeGreaterThan(0);
 await page.getByLabel('Follow the selected run as it moves across columns').uncheck();
});
test('board distinguishes merges, simulation completion, cancelled work and ticket revisions',async({page})=>{
 const state={runs:[run('merged','pr_merged'),run('closed','pr_closed_unmerged'),run('demo','reviewed',{mode:'simulation'}),run('linked','implementing',{backlog_item_id:'draft',approved_revision:1})],items:[{id:'draft',state:'sent_to_sdlc',revision:1,run_id:'linked',draft:{title:'Linked ticket'}},{id:'ready',state:'approved',revision:1,draft:{title:'Approved backlog ticket'}},{id:'new',state:'needs_clarification',revision:1,draft:{title:'Clarify requirement'}}]};
 await open(page,state);
 await expect(page.getByRole('region',{name:'Done · Merged',exact:true})).toContainText('Ticket merged');
 await expect(page.getByRole('region',{name:'Stopped / Closed',exact:true})).toContainText('Ticket closed');
 await expect(page.getByRole('region',{name:'Ready',exact:true})).toContainText('Approved backlog ticket');
 await expect(page.getByRole('region',{name:'Backlog',exact:true})).toContainText('Clarify requirement');
 await expect(page.getByRole('button',{name:/Linked ticket/})).toHaveCount(0);
 await page.getByLabel('Board mode').selectOption('simulation');
 await expect(page.getByRole('region',{name:'Demo Complete',exact:true})).toContainText('Ticket demo');
 await expect(page.getByRole('region',{name:'Done · Merged',exact:true})).toHaveCount(0);
 await expect(page.getByText('SIMULATION VIEW · Fixture activity only. No paid models or GitHub changes.')).toBeVisible();
 await page.getByLabel('Search board').fill('missing');await expect(page.locator('.board-card')).toHaveCount(0);
});
test('board stale connection, themes, keyboard access and simulation creation',async({page})=>{
 const state={runs:[run('one','planning')],items:[],fail:false};await open(page,state);
 const card=page.locator('[data-run-id="one"]');await expect(card).toBeVisible();
 for(const theme of ['light','dark']){
  await page.evaluate(theme=>document.documentElement.dataset.theme=theme,theme);
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy();
 }
 await card.focus();await page.keyboard.press('Enter');await expect(page.getByRole('region',{name:'Ticket transition history'})).toBeVisible();
 state.fail=true;await expect(page.getByText('Updates disconnected · displayed run data may be stale')).toBeVisible();
 await page.getByRole('button',{name:'+ Free simulation'}).click();
 await expect(page.getByRole('button',{name:'Create simulation',exact:true})).toBeVisible();
});

test('backlog card opens the exact draft and new manual ticket stays empty',async({page})=>{
 const draft={title:'Exact selected draft',requirement:'A sufficiently long requirement',acceptance_criteria:['Response is valid'],out_of_scope:'',constraints:'',dependencies:'',questions:[]};
 const state={runs:[],items:[{id:'selected',state:'draft',revision:1,draft,readiness:{ready:true,reasons:[]}}]};
 await open(page,state);await page.getByRole('button',{name:/Exact selected draft/}).click();await page.getByRole('button',{name:'Edit ticket in Backlog'}).click();
 await expect(page.getByRole('textbox',{name:'Ticket title',exact:true})).toHaveValue('Exact selected draft');
 await page.getByRole('button',{name:'New manual ticket'}).click();
 await expect(page.getByRole('textbox',{name:'Ticket title',exact:true})).toHaveValue('');
 await page.getByRole('button',{name:'Refresh backlog'}).click();
 await expect(page.getByRole('textbox',{name:'Ticket title',exact:true})).toHaveValue('');
});
test('published issues link once and edited revisions remain visible without writes',async({page})=>{
 const issue={number:12,url:'https://github.com/team/service/issues/12'};
 const state={runs:[run('issue','planning',{ticket:issue}),run('old','pr_merged',{backlog_item_id:'revised',approved_revision:1})],items:[{id:'published',state:'published',revision:1,issue,draft:{title:'Published issue duplicate'}},{id:'revised',state:'draft',revision:2,draft:{title:'New ticket revision'}}]};
 const writes:string[]=[];page.on('request',r=>{if(r.url().includes('/v1/')&&r.method()!=='GET')writes.push(r.url());});
 await open(page,state);
 await expect(page.getByRole('button',{name:/Published issue duplicate/})).toHaveCount(0);
 await expect(page.getByRole('button',{name:/New ticket revision/})).toBeVisible();
 await expect(page.locator('[data-run-id="old"]')).toHaveCount(1);
 expect(writes).toEqual([]);
});
test('column headers stay visible, empty stages can hide, and history closes with Escape',async({page})=>{
 const state={runs:Array.from({length:12},(_,i)=>run(`scroll-${i}`,'planning')),items:[]};
 await open(page,state);
 await expect(page.locator('[data-run-id="scroll-11"]')).toBeVisible();
 const planning=page.getByRole('region',{name:'Planning',exact:true});
 const header=planning.getByRole('heading');
 const before=await planning.evaluate(el=>el.querySelector('h3')!.getBoundingClientRect().top-el.getBoundingClientRect().top);
 const list=page.getByLabel('Planning tickets',{exact:true});
 await list.evaluate(el=>el.scrollTop=el.scrollHeight);
 const after=await planning.evaluate(el=>el.querySelector('h3')!.getBoundingClientRect().top-el.getBoundingClientRect().top);
 expect(after).toBe(before);
 expect(await list.evaluate(el=>el.scrollTop)).toBeGreaterThan(0);
 await page.getByLabel('Hide empty stages',{exact:true}).check();
 await expect(page.locator('.board-column')).toHaveCount(1);
 await expect(page.getByRole('button',{name:'Next stages',exact:true})).toBeDisabled();
 await list.evaluate(el=>el.scrollTop=0);
 await page.locator('[data-run-id="scroll-0"]').click();
 await expect(page.getByRole('region',{name:'Ticket transition history'})).toBeVisible();
 await page.keyboard.press('Escape');
 await expect(page.getByRole('region',{name:'Ticket transition history'})).toHaveCount(0);
 await expect(page.locator('[data-run-id="scroll-0"]')).toBeFocused();
 await page.getByLabel('Hide empty stages',{exact:true}).uncheck();
 await page.getByRole('navigation',{name:'Jump to delivery stage'}).getByRole('button',{name:/Done · Merged/}).click();
 await expect.poll(()=>page.locator('.delivery-board').evaluate(el=>el.scrollLeft)).toBeGreaterThan(0);
 expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy();
});

test('board scopes repositories and exposes historical stopped attempts explicitly',async({page})=>{
 const old=event('needs_attention');old.timestamp='2020-01-01T00:00:00Z';
 const earlier=event('needs_attention');earlier.timestamp=new Date(Date.now()-60000).toISOString();
 const state={runs:[run('current','implementing',{backlog_item_id:'b1',approved_revision:3}),run('superseded-v2','needs_attention',{backlog_item_id:'b1',approved_revision:2,events:[earlier]}),run('other','implementing',{repository:'team/other'}),run('old','needs_attention',{events:[old]})],items:[]};
 await open(page,state);
 await expect(page.locator('[data-run-id="other"]')).toHaveCount(0);
 await expect(page.locator('[data-run-id="old"]')).toHaveCount(0);
 await expect(page.locator('[data-run-id="superseded-v2"]')).toHaveCount(0);
 await expect(page.getByText(/2 historical stopped attempts hidden/)).toBeVisible();
 await page.getByLabel('Hide superseded / older stopped attempts').uncheck();
 await expect(page.locator('[data-run-id="old"]')).toBeVisible();
 await expect(page.locator('[data-run-id="superseded-v2"]')).toBeVisible();
 await page.getByLabel('Board repository').selectOption('all');
 await expect(page.locator('[data-run-id="other"]')).toBeVisible();
 await page.getByLabel('Board repository').selectOption('active');
 await expect(page.locator('[data-run-id="other"]')).toHaveCount(0);
});
test('inline approval is digest-bound and simulation review stays on the board',async({page})=>{
 const r=run('inline','awaiting_plan_approval',{mode:'simulation',plan:['Implement safely','Test behavior'],plan_digest:'plan-v1'});
 const state={runs:[r],items:[]};await open(page,state);
 await page.getByLabel('Board mode').selectOption('simulation');
 await page.locator('[data-run-id="inline"]').click();
 const approve=page.getByRole('button',{name:'Approve this plan',exact:true});
 await expect(approve).toBeDisabled();
 await page.getByRole('region',{name:'Plan review'}).getByRole('checkbox').check();
 r.plan_digest='plan-v2';r.revision++;
 await expect(approve).toBeDisabled();
 await page.getByRole('region',{name:'Plan review'}).getByRole('checkbox').check();
 await approve.click();
 await expect(page.getByRole('region',{name:'Development',exact:true})).toContainText('Ticket inline');
 r.state='ready_for_review';r.candidate='sim-candidate';r.events.push(event(r.state,4));
 await page.getByRole('button',{name:'Acknowledge simulated review',exact:true}).click();
 await expect(page.getByRole('region',{name:'Demo Complete',exact:true})).toContainText('Ticket inline');
 await expect(page.getByRole('heading',{name:'Delivery Board',exact:true})).toBeVisible();
});
test('inline backlog handoff requires paid acknowledgement and matching approved revision',async({page})=>{
 const item={id:'ready-item',state:'approved',revision:1,approved_revision:1,readiness:{ready:true},draft:{title:'Ready ticket',requirement:'Build a read-only endpoint',acceptance_criteria:['GET responds 200']}};
 const state={runs:[],items:[item]};await open(page,state);
 await page.getByRole('button',{name:/Ready ticket/}).click();
 const start=page.getByRole('button',{name:'Start SDLC run',exact:true});await expect(start).toBeDisabled();
 await page.getByLabel(/I authorize paid planning/).check();await expect(start).toBeEnabled();
 item.revision=2;item.approved_revision=2;
 await expect(start).toBeDisabled();
 await page.getByLabel(/I authorize paid planning/).check();
 const request=page.waitForRequest(r=>r.url().endsWith('/handoff'));
 await start.click();expect((await request).postDataJSON().approved_revision).toBe(2);
 await expect(page.getByRole('heading',{name:'Delivery Board',exact:true})).toBeVisible();
});
test('paid handoff follows the ticket policy and invalidates consent when it changes', async ({page}) => {
 const item={id:'ready-item',state:'approved',revision:1,approved_revision:1,readiness:{ready:true},plan_approval_mode:'auto_when_clear',draft:{title:'Ready for clear plan'}};
 await open(page,{runs:[],items:[item],planMode:'manual'});
 await page.getByRole('button',{name:/Ready for clear plan/}).click();
 const start=page.getByRole('button',{name:'Start SDLC run',exact:true});
 await page.getByLabel(/authorize paid planning and implementation/).check();
 await expect(start).toBeEnabled();
 item.plan_approval_mode='manual';
 await expect(page.getByLabel(/Implementation requires human plan approval/)).not.toBeChecked();
 await expect(start).toBeDisabled();
 await page.getByLabel(/Implementation requires human plan approval/).check();
 const request=page.waitForRequest(r=>r.url().endsWith('/handoff'));
 await start.click();
 expect((await request).postDataJSON()).toEqual({approved_revision:1,expected_plan_approval_mode:'manual'});
});
test('pending epics surface on delivery board with Backlog guidance and Open in Epics navigation',async({page})=>{
 const pendingEpic={id:'e-pending',title:'Search tasks fast',state:'ready_for_approval',revision:2,repository:'team/service',ticket_count:2,question_count:1};
 const fullEpic={id:'e-pending',repository:'team/service',state:'ready_for_approval',revision:2,rounds:1,items:[],goal:{title:'Search tasks fast',outcome:'Find tasks quickly',success_criteria:['GET returns matches'],out_of_scope:'',constraints:''},proposal:{questions:[],tickets:[],risks:[],rationale:''}};
 await open(page,{runs:[],items:[],epics:[pendingEpic],epicDetails:[fullEpic]});
 const callout=page.getByRole('region',{name:'Pending epics'});
 await expect(callout).toContainText('1 pending epic awaiting breakdown approval or ticket creation');
 await expect(callout).toContainText('Search tasks fast');
 await expect(callout).toContainText('2 drafted stories · 1 open questions');
 await expect(page.getByRole('region',{name:'Backlog',exact:true})).toContainText('1 pending epic above — approve and create tickets in Epics & Queue to populate Backlog.');
 await callout.getByRole('button',{name:'Open in Epics →'}).click();
 await expect(page.getByRole('heading',{name:'Epic planning',exact:true})).toBeVisible();
 await expect(page.getByText('ready for approval · revision 2',{exact:true})).toBeVisible();
});
test('stopped pre-PR live run supports confirmed retry attempt and links existing retries',async({page})=>{
 const failed=run('live-failed','needs_attention',{mode:'live',revision:3,pr:null});
 const retriedParent=run('live-old-parent','needs_attention',{mode:'live',revision:2,pr:null,recovery_run_id:'live-retry-target'});
 const retryTarget=run('live-retry-target','implementing',{mode:'live',revision:1});
 await open(page,{runs:[failed,retriedParent,retryTarget],items:[]});
 await page.locator('[data-run-id="live-failed"]').click();
 const retryBox=page.getByRole('region',{name:'Retry failed run'});
 const btn=retryBox.getByRole('button',{name:'Retry attempt',exact:true});
 await expect(btn).toBeDisabled();
 await retryBox.getByRole('checkbox').check();
 await expect(btn).toBeEnabled();
 const req=page.waitForRequest(r=>r.url().endsWith('/v1/runs/live-failed/retry'));
 await btn.click();
 expect((await req).postDataJSON()).toEqual({expected_revision:3,confirmed:true});
 await expect(page.getByRole('heading',{name:'Workflow runs',exact:true})).toBeVisible();
 await page.getByRole('button',{name:'Delivery Board',exact:true}).click();
 await page.getByLabel('Hide superseded / older stopped attempts').uncheck();
 await page.locator('[data-run-id="live-old-parent"]').click();
 await page.getByRole('button',{name:'Open retry run →'}).click();
 await expect(page.getByRole('heading',{name:'Workflow runs',exact:true})).toBeVisible();
 await expect(page.getByRole('heading',{name:'Ticket live-retry-target',exact:true})).toBeVisible();
});
test('expand all columns, compact cards, completed-column cap, and wide layout work cleanly',async({page})=>{
 const isDesktop=page.viewportSize()!.width>860;
 if(isDesktop)await page.setViewportSize({width:1280,height:680});
 const state={runs:Array.from({length:9},(_,i)=>run(`exp-${i}`,'pr_merged',{title:`[Pilot 0${i+1}] Delete a task and release its capacity slot cleanly`,pr:{number:i+1,url:`https://github.com/o/r/pull/${i+1}`}})),items:[]};
 await open(page,state);
 const doneCol=page.getByRole('region',{name:'Done · Merged',exact:true});
 await expect(doneCol.locator('.board-card')).toHaveCount(4);
 const moreBtn=doneCol.getByRole('button',{name:'Show all 9 (+5 older)'});
 await expect(moreBtn).toBeVisible();
 const doneCards=doneCol.locator('.board-column-cards');
 const metaY=await doneCol.locator('.board-done-meta').first().evaluate(el=>{
  const s=el.querySelector('.board-state-done')!;
  const t=el.querySelector('small')!;
  const sr=s.getBoundingClientRect(),tr=t.getBoundingClientRect();
  return {diff:Math.abs((sr.top+sr.height/2)-(tr.top+tr.height/2)),color:getComputedStyle(s).color};
 });
 expect(metaY.diff).toBeLessThanOrEqual(4);
 if(isDesktop){
  const fits=await doneCards.evaluate(el=>el.scrollHeight<=el.clientHeight);
  expect(fits).toBe(true);
  const visibleWithoutScroll=await doneCol.evaluate(col=>{
   const cards=col.querySelector('.board-column-cards')!.getBoundingClientRect();
   const btn=col.querySelector('.board-col-more')!.getBoundingClientRect();
   return btn.bottom<=cards.bottom+1;
  });
  expect(visibleWithoutScroll).toBe(true);
 }
 await moreBtn.click();
 await expect(doneCol.locator('.board-card')).toHaveCount(9);
 await doneCol.getByRole('button',{name:'Show latest 4'}).click();
 await expect(doneCol.locator('.board-card')).toHaveCount(4);
 if(isDesktop){
  const fitsAfter=await doneCards.evaluate(el=>el.scrollHeight<=el.clientHeight);
  expect(fitsAfter).toBe(true);
 }
 await expect(page.locator('.delivery-board')).not.toHaveClass(/board-expanded/);
 await page.getByLabel('Compact cards').check();
 await expect(page.locator('.delivery-board')).toHaveClass(/board-compact/);
 await page.getByLabel('Expand all columns (full board view)').check();
 await expect(page.locator('.delivery-board')).toHaveClass(/board-expanded/);
 const maxH=await page.locator('.board-column').first().evaluate(el=>getComputedStyle(el).overflow);
 expect(maxH).toBe('visible');
 await page.reload();
 await expect(page.locator('.delivery-board')).toHaveClass(/board-expanded/);
 await expect(page.locator('.delivery-board')).toHaveClass(/board-compact/);
 if(page.viewportSize()!.width>860){
  await page.setViewportSize({width:1920,height:1080});
  for(const tab of ['Backlog','Ticket intake','Repositories','Delivery Board']){
   await page.getByRole('button',{name:tab,exact:true}).click();
   const layout=await page.evaluate(()=>{const aside=document.querySelector('aside')!.getBoundingClientRect();const main=document.querySelector('main')!.getBoundingClientRect();return {gap:Math.round(main.left-aside.right),width:Math.round(main.width),overflow:document.documentElement.scrollWidth>innerWidth};});
   expect(layout.gap).toBe(0);
   expect(layout.width).toBeGreaterThan(1500);
   expect(layout.overflow).toBe(false);
  }
 }
});

test('external ticket identity follows a run from its board card to its evidence',async({page})=>{
 const ticket={provider:'linear',key:'OPS-42',url:'https://linear.app/example/issue/OPS-42'};
 await open(page,{runs:[run('external','planning',{ticket})],items:[]});
 const card=page.locator('[data-run-id="external"]');
 await expect(card).toContainText('Linear · OPS-42');
 await card.click();
 const history=page.getByRole('region',{name:'Ticket transition history'});
 await expect(history.getByRole('link',{name:/OPS-42/})).toHaveAttribute('href',ticket.url);
 await history.getByRole('button',{name:'Open run, approvals & evidence'}).click();
 await expect(page.getByRole('link',{name:/Linear · OPS-42/})).toHaveAttribute('href',ticket.url);
});

test('retry only missing reviews with explicit authorization bound to the commit',async({page})=>{
 const candidate='a'.repeat(40);
 const paused=run('live-review','awaiting_review_retry',{candidate,pending_reviews:['code_review'],revision:6,spent:5,recorded_cost_range_usd:[0.21,0.32]});
 await open(page,{runs:[paused],items:[]});
 await page.locator('[data-run-id="live-review"]').click();
 await page.getByRole('button',{name:'Open run, approvals & evidence'}).click();
 await expect(page.getByText(/Recorded usage only/)).toContainText('$0.2100 – $0.3200');
 await expect(page.getByRole('region',{name:'Retry failed run'})).toHaveCount(0);
 const request=page.waitForRequest(r=>r.url().endsWith('/commands'));
 await page.getByRole('button',{name:'Authorize 1 paid review call and retry'}).click();
 expect((await request).postDataJSON()).toMatchObject({action:'retry_reviews',confirmed:true,candidate,expected_revision:6});
});

test('manual merge confirmation resets on edit and preserves the stopped run',async({page})=>{
 const sha='c'.repeat(40);
 const stopped=run('live-stopped','needs_attention',{approved_plan:'plan',backlog_item_id:'abc12345-1234',approved_revision:1,revision:5,pr:null});
 await open(page,{runs:[stopped],items:[]});
 await page.locator('[data-run-id="live-stopped"]').click();
 await page.getByRole('button',{name:'Open run, approvals & evidence'}).click();
 await page.getByText('Already merged on GitHub? Link the PR').click();
 const number=page.getByLabel('PR number',{exact:true});
 const confirm=page.getByLabel(/I verified this PR delivers/);
 const link=page.getByRole('button',{name:'Verify and link merged PR'});
 await number.fill('12');
 await expect(link).toBeDisabled();
 await page.getByLabel(/PR head commit SHA/).fill(sha);
 await confirm.check();
 await number.fill('13');
 await expect(confirm).not.toBeChecked();
 await confirm.check();
 await page.route('**/pr/reconcile',async route=>{
   expect(route.request().postDataJSON()).toEqual({number:13,expected_head:sha,expected_revision:5,confirmed:true});
   Object.assign(stopped,{automation_state:'needs_attention',state:'pr_merged',pr:{number:13,url:'https://github.com/team/service/pull/13',candidate:sha},pr_lifecycle:{state:'pr_merged',head:sha,merge_commit_sha:'d'.repeat(40)}});
   await route.fulfill({json:{state:'pr_merged'}});
 });
 await link.click();
 await expect(page.getByText(/Manually linked merge/)).toBeVisible();
 await expect(page.getByRole('button',{name:'Retry attempt'})).toHaveCount(0);
});

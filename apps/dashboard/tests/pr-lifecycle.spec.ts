import {test,expect} from './fixtures';
async function setup(page:any, external=false, state='pr_conflicted') {
 let recoveries=0;
 const status={state,head:'b'.repeat(40),base:'c'.repeat(40),external_head:external,checked_at:'2026-12-03T12:00:00Z',...(state==='pr_merged'?{merge_commit_sha:'d'.repeat(40),merged_at:'2026-12-03T11:00:00Z'}:{})};
 const run={id:'live-pr-fixture',mode:'live',title:'Recover task endpoint',requirement:'Preserve task behavior',criteria:['Keep existing tasks'],state:state==='pr_merged'?'pr_merged':'pr_opened',revision:10,generation:1,budget:7,spent:5,reserved:0,cycle:0,plan:[],plan_digest:'old-plan',candidate:'b'.repeat(40),evidence:[],events:[],pr:{number:2,url:'https://github.com/example/task-tracker-pilot/pull/2',candidate:'b'.repeat(40)}};
 await page.route('**/v1/**',async(route:any)=>{
  const path=new URL(route.request().url()).pathname;
  if(path.endsWith('/pr/refresh'))return route.fulfill({json:status});
  if(path.endsWith('/pr/recover')){recoveries++;expect(route.request().postDataJSON()).toEqual({expected_head:status.head,expected_base:status.base,confirmed:true});return route.fulfill({status:202,json:{id:'live-recovery'}});}
  return route.fulfill({json:path.endsWith('/health')?{status:'ok'}:path==='/v1/runs'?[run]:path.endsWith('/live-recovery')?{...run,id:'live-recovery',title:'Fresh recovery plan',state:'awaiting_plan_approval',pr:null,spent:1,evidence:[],candidate:null}:run});
 });
 await page.goto('/');
 return ()=>recoveries;
}
test('refresh is free and recovery requires explicit confirmation',async({page})=>{
 const count=await setup(page);
 await page.getByRole('button',{name:'Refresh PR Status'}).click();
 await expect(page.getByText('pr conflicted',{exact:true})).toBeVisible();
 await page.getByRole('button',{name:'Update Against Latest main & Reverify'}).click();
 expect(count()).toBe(0);
 await expect(page.getByRole('dialog')).toContainText('paid planning');
 await page.getByRole('button',{name:'Cancel',exact:true}).click();
 expect(count()).toBe(0);
 await page.getByRole('button',{name:'Update Against Latest main & Reverify'}).click();
 await page.getByRole('button',{name:'Confirm recovery and planning'}).click();
 await expect(page.getByRole('heading',{name:'Fresh recovery plan',exact:true})).toBeVisible();
 expect(count()).toBe(1);
});
test('external commits block recovery and show a clear reason',async({page})=>{
 await setup(page,true);await page.getByRole('button',{name:'Refresh PR Status'}).click();
 await expect(page.getByText(/Recovery is blocked to protect external commits/)).toBeVisible();
 await expect(page.getByRole('button',{name:'Update Against Latest main & Reverify'})).toHaveCount(0);
});
test('merged PR shows merge SHA and no recovery action',async({page})=>{
 await setup(page,false,'pr_merged');await page.getByRole('button',{name:'Refresh PR Status'}).click();
 await expect(page.getByText('d'.repeat(40),{exact:true})).toBeVisible();
 await expect(page.getByText('REAL MERGES',{exact:true}).locator('..')).toContainText('1');
 await expect(page.getByRole('button',{name:'Update Against Latest main & Reverify'})).toHaveCount(0);
 await page.setViewportSize({width:390,height:844});
 expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy();
});

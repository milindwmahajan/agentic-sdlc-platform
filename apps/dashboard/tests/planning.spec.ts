import {test, expect} from './fixtures';
function fixture() {
  return {id:'live-discussion', mode:'live', title:'Create a task', requirement:'Create tasks with bounded capacity',
    criteria:['Concurrent requests must not exceed capacity'], state:'awaiting_plan_approval', revision:2, generation:1,
    budget:7, spent:1, reserved:0, cycle:0, plan:['Use atomic capacity checks', 'Decision: Use the existing lock', 'Risk: Concurrent mutation', 'AC-1: Race requests for the last slot'],
    plan_digest:'version-one', candidate:null, evidence:[], events:[], discussion_enabled:true, discussion_spent:0, discussion_budget:3,
    questions:[] as string[], discussion:[] as any[], plan_versions:[] as any[]};
}
test('discussion changes version and approval requires latest plan confirmation', async ({page}) => {
  let run=fixture(); let sends=0;
  await page.route('**/v1/**', async route => {
    const path=new URL(route.request().url()).pathname;
    if(path.endsWith('/commands')) {
      const command=route.request().postDataJSON();
      expect(command.plan_digest).toBe(run.plan_digest);
      expect(command.expected_revision).toBe(run.revision);
      if(command.action==='discuss_plan') {
        sends++; expect(command.message).toBe('Explain the concurrency test');
        run={...run, generation:2, revision:4, plan_digest:'version-two', discussion_spent:1,
          plan_versions:[{version:1, plan:run.plan, questions:[], digest:'version-one'}, {version:2, plan:run.plan, questions:[], digest:'version-two'}],
          discussion:[{role:'owner',message:command.message,version:1,timestamp:''},{role:'planner',message:'Twenty requests compete for the last slot.',change_summary:'Added a synchronized start.',version:2,timestamp:''}]};
      } else {
        expect(command.action).toBe('approve_plan'); expect(command.plan_digest).toBe('version-two');
        run={...run,state:'implementing',revision:5};
      }
      return route.fulfill({json:{status:'applied'}});
    }
    return route.fulfill({json:path.endsWith('/health')?{status:'ok'}:path.endsWith('/status')?{ready:true}:path==='/v1/runs'?[run]:run});
  });
  await page.goto('/');
  const approval=page.getByRole('button',{name:'Approve this plan'});
  await expect(approval).toBeDisabled(); await page.getByRole('checkbox').check(); await expect(approval).toBeEnabled();
  await page.getByLabel('Your question or requested change').fill('Explain the concurrency test');
  await expect(approval).toBeDisabled(); await page.getByRole('button',{name:'Send to planner'}).click();
  await expect(page.getByText('Twenty requests compete for the last slot.',{exact:true})).toBeVisible();
  await expect(page.getByText('2 of 3 replies remaining')).toBeVisible();
  await expect(page.getByRole('checkbox')).not.toBeChecked(); await expect(approval).toBeDisabled();
  await page.getByText('Previous plan versions (1)',{exact:true}).click();
  await expect(page.getByText('Version 1 · superseded')).toBeVisible();
  await page.screenshot({path:new URL('../../../.artifacts/plan-discussion-desktop.png',import.meta.url).pathname,fullPage:true});
  await page.setViewportSize({width:390,height:844});
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy();
  await page.screenshot({path:new URL('../../../.artifacts/plan-discussion-mobile.png',import.meta.url).pathname,fullPage:true});
  await page.getByRole('checkbox').check(); await approval.click();
  await expect(page.locator('.badge')).toHaveText('implementing'); expect(sends).toBe(1);
});
test('blocking questions and exhausted discussion prevent approval', async ({page})=>{
  const run={...fixture(),questions:['What is the required retention period?'],discussion_spent:3};
  await page.route('**/v1/**',route=>{
    const path=new URL(route.request().url()).pathname;
    return route.fulfill({json:path.endsWith('/health')?{status:'ok'}:path.endsWith('/status')?{ready:true}:path==='/v1/runs'?[run]:run});
  });
  await page.goto('/');
  await expect(page.getByText('Answers needed before approval')).toBeVisible();
  await expect(page.getByRole('checkbox')).toBeDisabled();
  await expect(page.getByRole('button',{name:'Approve this plan'})).toBeDisabled();
  await expect(page.getByRole('button',{name:'Send to planner'})).toBeDisabled();
  await expect(page.getByText('Discussion limit reached.',{exact:false})).toBeVisible();
});
test('failed discussion preserves draft and retry key', async ({page})=>{
  const run=fixture(); const commands:any[]=[];
  await page.route('**/v1/**',route=>{
    const path=new URL(route.request().url()).pathname;
    if(path.endsWith('/commands')) {
      commands.push(route.request().postDataJSON());
      return route.fulfill({status:503,json:{detail:'Temporary service failure'}});
    }
    return route.fulfill({json:path.endsWith('/health')?{status:'ok'}:path.endsWith('/status')?{ready:true}:path==='/v1/runs'?[run]:run});
  });
  await page.goto('/'); const input=page.getByLabel('Your question or requested change');
  await input.fill('Explain recovery'); await page.getByRole('button',{name:'Send to planner'}).click();
  await expect(page.getByRole('alert')).toContainText('Temporary service failure'); await expect(input).toHaveValue('Explain recovery');
  await page.getByRole('button',{name:'Send to planner'}).click();
  await expect(page.getByRole('alert')).toContainText('Temporary service failure');
  expect(commands).toHaveLength(2); expect(commands[1].command_id).toBe(commands[0].command_id);
});

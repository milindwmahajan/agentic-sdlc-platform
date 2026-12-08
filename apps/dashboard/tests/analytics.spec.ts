import {test,expect} from './fixtures';
function result(mode:string){return {mode,generated_at:new Date().toISOString(),funnel:[{label:'Runs started',count:mode==='live'?4:2},{label:mode==='live'?'Confirmed merges':'Demos completed',count:1}],durations:[{label:'agent_work',mean_seconds:120,median_seconds:60,samples:2},{label:'human_wait',mean_seconds:null,median_seconds:null,samples:0}],quality:{first_pass:1,verification_attempts:2,first_pass_rate:.5,repair_recoveries:1,review_blocks:0,failure_reasons:[{label:'unit_tests',count:1}]},telemetry:[],completed_call_accounting:0,reserved_or_unconfirmed_calls:0,open_intervals:2,invalid_intervals:0,undated_runs:1,notes:['Missing token records are not zero cost.'],truncated:false};}
test('analytics separates modes, scopes and windows in both themes',async({page})=>{
 const queries:string[]=[];let failed=false;
 await page.route('**/v1/**',async route=>{const url=new URL(route.request().url());if(url.pathname==='/v1/analytics'){queries.push(url.search);return route.fulfill({status:failed?503:200,json:result(url.searchParams.get('mode')||'live')});}return route.fulfill({json:url.pathname==='/v1/health'?{status:'ok'}:url.pathname==='/v1/live/status'?{ready:true}:[]});});
 await page.goto('/');await page.getByRole('button',{name:'Analytics',exact:true}).click();
 await expect(page.getByText('LIVE ENGINEERING · Confirmed merges are not production deployments')).toBeVisible();
 await expect(page.getByRole('img',{name:'Delivery stage counts'})).toContainText('Confirmed merges');
 for(const theme of ['light','dark']){await page.evaluate(t=>document.documentElement.dataset.theme=t,theme);expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy();}
 await page.getByLabel('Analytics mode').selectOption('simulation');
 await expect(page.getByRole('img',{name:'Delivery stage counts'})).toContainText('Demos completed');
 await expect(page.getByRole('img',{name:'Delivery stage counts'})).not.toContainText('Confirmed merges');
 await page.getByLabel('Analytics repository').selectOption('all');await page.getByLabel('Analytics window').selectOption('7d');
 await expect.poll(()=>queries.at(-1)).toContain('scope=all&window=7d');
 await expect(page.getByText('Not available',{exact:true}).first()).toBeVisible();
 await page.screenshot({path:`../../.artifacts/analytics-${test.info().project.name}.png`,fullPage:true});
 failed=true;await page.getByLabel('Analytics window').selectOption('all');await expect(page.getByRole('alert')).toContainText('Analytics unavailable');
 await expect(page.getByRole('img',{name:'Delivery stage counts'})).toHaveCount(0);
});

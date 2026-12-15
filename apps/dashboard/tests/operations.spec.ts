import {test,expect} from './fixtures';
for(const width of [1280,390]){
 test(`system health shows policies, degraded services and disk at ${width}px`,async({page})=>{
  await page.setViewportSize({width,height:900});
  await page.route('**/v1/**',async route=>{
   const path=new URL(route.request().url()).pathname;
   const data=path.endsWith('/operations')?{spending:{status:'blocked',limits:{studio:20000000,repository:12000000,epic:9000000},remaining:0,held:1000000,settled:19000000,pending:1,rate_version:'2026-12-11'},api:{status:'ok'},database:{status:'ok',pgvector:'0.8.0',schema_version:10},temporal:{status:'unavailable'},live_worker:{status:'unhealthy'},ticket_watcher:{status:'ok'},sandbox:{status:'unknown'},disk:{status:'warning',free_bytes:3*1024**3,total_bytes:100*1024**3},host_disk:{status:'blocked',free_bytes:1.8*1024**3,total_bytes:228*1024**3},disk_scope:'Docker runtime filesystem; physical host capacity is checked by scripts/doctor.py'}:path.endsWith('/health')?{status:'ok'}:path.endsWith('/status')?{ready:false}:[];
   await route.fulfill({json:data});
  });
  await page.goto('/');await page.getByRole('button',{name:'System health',exact:true}).click();
  const panel=page.getByRole('region',{name:'System Health & Operations'});
  const spend=panel.getByRole('region',{name:'Studio spending'});
  await expect(spend).toContainText('$0.00 available');
  await expect(spend).toContainText('$1.00 reserved');
  await expect(spend).toContainText('Each epic has a $9.00 limit');
  await expect(spend).toContainText('Paid work is blocked');
  await expect(spend).toContainText('before retrying');
  await expect(panel).toContainText('Plan Approval: Human Required');
  await expect(panel).toContainText('Merge Policy: Manual');
  await expect(panel.locator('code')).not.toBeVisible();
  await panel.getByText('Diagnostics & local checks',{exact:true}).click();
  await expect(panel.locator('code')).toBeVisible();
  await expect(panel).toContainText('unavailable');await expect(panel).toContainText('3.0 GiB free');
  await expect(panel).toContainText('Free space low — run docker builder prune on the host to reclaim build cache.');
  await expect(panel.locator('.health-healthy')).toHaveCount(3);
  await expect(panel.locator('.health-critical')).toHaveCount(3);
  await expect(panel.locator('.health-caution')).toHaveCount(1);
  await expect(panel.locator('.health-unknown')).toHaveCount(1);
  for (const theme of ['light', 'dark']) {
   await page.evaluate(theme=>document.documentElement.dataset.theme=theme,theme);
   const colors=await panel.locator('.health-status').evaluateAll(nodes=>nodes.map(node=>getComputedStyle(node).color));
   expect(new Set(colors).size).toBe(4);
   expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy();
  }
 });
}
test('system health failure is actionable and refresh recovers',async({page})=>{
 let failed=true;
 await page.route('**/v1/**',async route=>{
  const path=new URL(route.request().url()).pathname;
  if(path.endsWith('/operations'))return route.fulfill({status:failed?503:200,json:failed?{}:{api:{status:'ok'}}});
  return route.fulfill({json:path.endsWith('/health')?{status:'ok'}:path.endsWith('/status')?{ready:false}:[]});
 });
 await page.goto('/');await page.getByRole('button',{name:'System health',exact:true}).click();
 await expect(page.getByRole('alert')).toContainText('Try refreshing');failed=false;
 await page.getByRole('button',{name:'Refresh system health'}).click();
 await expect(page.getByRole('region',{name:'System Health & Operations'})).toContainText('Human Required');
 await expect(page.getByRole('alert')).toHaveCount(0);
 await expect(page.locator('.health-healthy')).toHaveCount(1);
 failed=true;
 await page.getByRole('button',{name:'Refresh system health'}).click();
 await expect(page.getByRole('alert')).toContainText('out of date');
 await expect(page.locator('.health-healthy')).toHaveCount(0);
 await expect(page.locator('.health-unknown')).toHaveCount(8);
});

test('system health shows LangSmith tracing status when present', async ({page}) => {
 let enabled = true;
 await page.route('**/v1/**', async route => {
  const path = new URL(route.request().url()).pathname;
  const ops = {
   api: {status: 'ok'},
   database: {status: 'ok', pgvector: '0.8.0', schema_version: 14},
   temporal: {status: 'ok'},
   live_worker: {status: 'ok'},
   ticket_watcher: {status: 'ok'},
   sandbox: {status: 'ok'},
   disk: {status: 'ok'},
   host_disk: {status: 'ok'},
   tracing: enabled
    ? {enabled: true, mode: 'scrubbed', project: 'agentic-sdlc-platform'}
    : {enabled: false, mode: 'off', project: null},
   disk_scope: 'Docker runtime filesystem',
  };
  return route.fulfill({json: path.endsWith('/operations') ? ops : path.endsWith('/health') ? {status: 'ok'} : []});
 });
 await page.goto('/');
 await page.getByRole('button', {name: 'System health', exact: true}).click();
 const panel = page.getByRole('region', {name: 'System Health & Operations'});
 await expect(panel.locator('.tracing-status')).toContainText('Active (scrubbed) · agentic-sdlc-platform');
 enabled = false;
 await page.getByRole('button', {name: 'Refresh system health'}).click();
 await expect(panel.locator('.tracing-status')).toContainText('Disabled');
});

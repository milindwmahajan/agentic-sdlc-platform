import {test,expect} from '@playwright/test';
for(const width of [1440,390])for(const theme of ['light','dark']){
 test(`deployed ${width}px ${theme}: shell and theme`,async({page})=>{
  await page.setViewportSize({width,height:width===390?844:1000});
  await page.addInitScript(value=>localStorage.setItem('sdlc-theme',value),theme);
  await page.goto('/');
  await expect(page.locator('html')).toHaveAttribute('data-theme',theme);
  await expect(page.locator('.connection')).toContainText('Live runner ready');
  await expect(page.locator('.run-item').first()).toBeVisible();
  const verified=page.getByRole('button',{name:/Expose application version through GET \/version/});
  if(await verified.count()){await verified.click();await expect(page.locator(".run-title")).toHaveText("Expose application version through GET /version");await expect(page.locator(".run-item[aria-current=true]")).toContainText("Expose application version through GET /version");}
  await expect(page.locator('.run-title')).toBeVisible();
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy();
  await page.evaluate(()=>{window.scrollTo(0,0);document.querySelector(".run-list")!.scrollTop=0;});
  await page.screenshot({path:`../../.artifacts/m6-${width===390?'mobile':'desktop'}-${theme}.png`,fullPage:false});
  const operations = page.waitForResponse(response => new URL(response.url()).pathname === '/v1/operations' && response.ok());
  await page.getByRole('button',{name:'System health',exact:true}).click();
  const {policy} = await (await operations).json();
  await expect(page.getByRole('region',{name:'System Health & Operations'})).toContainText(
    `Plan Approval: ${policy.plan_approval} · Merge Policy: Manual`
  );
  await expect(page.locator('.workbench')).toHaveCount(0);
  await expect(page.locator('.health-healthy').first()).toBeVisible();
  await page.getByRole('button',{name:'Delivery Board',exact:true}).click();
  await expect(page.getByRole('region',{name:'Delivery Board',exact:true})).toBeVisible();
  await expect(page.getByText('Loading backlog…',{exact:true})).toHaveCount(0);
  await expect(page.locator('.board-card').first()).toBeVisible();
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy();
  await page.screenshot({path:`../../.artifacts/board-${width}-${theme}.png`,fullPage:false});
 });
}

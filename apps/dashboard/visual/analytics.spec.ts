import {test,expect} from '@playwright/test';
for(const width of [1440,390])for(const theme of ['light','dark']){
 test(`deployed analytics ${width}px ${theme}`,async({page})=>{
  await page.setViewportSize({width,height:1000});
  await page.addInitScript(t=>localStorage.setItem('sdlc-theme',t),theme);
  await page.goto('/');await page.getByRole('button',{name:'Analytics',exact:true}).click();
  await expect(page.getByRole('img',{name:'Delivery stage counts'})).toContainText('Verified PRs opened');
  await expect(page.getByText('LIVE ENGINEERING · Confirmed merges are not production deployments')).toBeVisible();
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy();
  await page.screenshot({path:`../../.artifacts/analytics-live-${width}-${theme}.png`,fullPage:true});
  await page.getByLabel('Analytics mode').selectOption('simulation');
  await expect(page.getByRole('img',{name:'Delivery stage counts'})).toContainText('Demos completed');
  await page.getByLabel('Analytics repository').selectOption('all');
  await page.getByLabel('Analytics window').selectOption('all');
  await expect(page.getByRole('img',{name:'Delivery stage counts'})).toBeVisible();
  await expect(page.getByRole('alert')).toHaveCount(0);
 });
}

import {test as base, expect} from '@playwright/test';
export {expect};
export const test=base.extend({page:async({page},use)=>{
 const goto=page.goto.bind(page);
 page.goto=async (...args:Parameters<typeof page.goto>)=>{
  await page.route('**/v1/auth/status',r=>r.fulfill({json:{mode:'local',authenticated:true,actor:{label:'local-owner'}}}));
  return goto(...args);
 };
 await use(page);
}});

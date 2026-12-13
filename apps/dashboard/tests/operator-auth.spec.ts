import {test,expect} from '@playwright/test';
import {createHash} from 'node:crypto';

test('operator gate signs in, protects writes, exports evidence and signs out',async({page})=>{
 let authenticated=false;
 const bundle={schema_version:1,run:{id:'audit-run'},verification:[]};
 const value={bundle,integrity:{algorithm:'sha256',digest:createHash('sha256').update(JSON.stringify(bundle)).digest('hex')}};
 const run={id:'audit-run',title:'Audit fixture',requirement:'Verify approved work',criteria:['Evidence is downloadable'],state:'reviewed',revision:2,generation:1,budget:7,spent:0,reserved:0,cycle:0,plan:[],plan_digest:'plan',candidate:'a',evidence:[],events:[]};
 await page.route('**/v1/**',async route=>{
  const path=new URL(route.request().url()).pathname,method=route.request().method();
  if(path==='/v1/auth/status')return route.fulfill({json:{mode:'token',authenticated}});
  if(path==='/v1/auth/session'){
   if(method==='DELETE'){expect(route.request().headers()['x-sdlc-csrf']).toBe('test-csrf');authenticated=false;return route.fulfill({json:{authenticated:false}});}
   if(route.request().postDataJSON().token!=='fixture-token')return route.fulfill({status:401,json:{detail:'Invalid operator token'}});
   authenticated=true;return route.fulfill({json:{mode:'token',authenticated:true,csrf:'test-csrf',actor:{label:'Release Operator'}}});
  }
  expect(authenticated).toBe(true);
  if(path.endsWith('/audit-bundle'))return route.fulfill({json:value});
  return route.fulfill({json:path.endsWith('/health')?{status:'ok'}:path==='/v1/runs'?[run]:run});
 });
 await page.goto('/');
 await expect(page.getByRole('heading',{name:'Sign in to SDLC Studio'})).toBeVisible();
 await page.getByLabel('Operator token').fill('wrong');await page.getByRole('button',{name:'Sign in',exact:true}).click();
 await expect(page.getByRole('alert')).toContainText('Invalid operator token');
 await page.getByLabel('Operator token').fill('fixture-token');await page.getByRole('button',{name:'Sign in',exact:true}).click();
 await expect(page.getByText('Signed in as Release Operator')).toBeVisible();
 const downloaded=page.waitForEvent('download');await page.getByRole('button',{name:'Export audit bundle'}).click();
 const download=await downloaded;expect(download.suggestedFilename()).toBe('sdlc-audit.json');
 const stream=await download.createReadStream();const chunks=[];for await(const chunk of stream!)chunks.push(chunk);const actual=JSON.parse(Buffer.concat(chunks).toString());
 expect(actual.integrity.digest).toBe(createHash('sha256').update(JSON.stringify(actual.bundle)).digest('hex'));
 await page.getByRole('button',{name:'Sign out',exact:true}).click();
 await expect(page.getByRole('heading',{name:'Sign in to SDLC Studio'})).toBeVisible();
 expect(await page.evaluate(()=>localStorage.getItem('operator-token'))).toBeNull();
});

test('authentication outage fails closed with retry',async({page})=>{
 await page.route('**/v1/auth/status',r=>r.fulfill({status:503,json:{detail:'Unavailable'}}));
 await page.goto('/');await expect(page.getByRole('alert')).toContainText('Unable to verify operator access');
 await expect(page.getByRole('button',{name:'Free simulation'})).toHaveCount(0);
 await expect(page.getByRole('button',{name:'Retry'})).toBeVisible();
});

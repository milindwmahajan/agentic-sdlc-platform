import {test,expect} from './fixtures';
import {modelCatalog} from './model-fixtures';

test('automatic policy needs explicit acknowledgement and reports unmet prerequisites',async({page})=>{
 let saves=0;
 await page.route('**/v1/**',route=>{
  const path=new URL(route.request().url()).pathname;
  if(path==='/v1/merge-policy'){
   if(route.request().method()==='POST'){saves++;return route.fulfill({status:422,json:{detail:'Strict branch protection and check-read permissions required'}});}
   return route.fulfill({json:{mode:'manual',revision:0}});
  }
  if(path==='/v1/merge-policy/check')return route.fulfill({json:{ready:false,reason:'Check-read permissions missing'}});
  return route.fulfill({json:path.endsWith('/health')?{status:'ok'}:path.endsWith('/status')?{ready:true}:[]});
 });
 await page.goto('/');await page.getByRole('button',{name:'Merge configuration',exact:true}).click();
 const panel=page.getByRole('region',{name:'Merge configuration'});
 await panel.getByLabel('Default merge behavior',{exact:true}).selectOption('automatic');
 await expect(panel.getByRole('button',{name:'Save merge policy'})).toBeDisabled();
 await panel.getByRole('checkbox').check();
 await panel.getByRole('button',{name:'Save merge policy'}).click();
 await expect(panel.getByRole('status')).toContainText('Strict branch protection');expect(saves).toBe(1);
 await panel.getByRole('button',{name:'Check prerequisites'}).click();
 await expect(panel.getByRole('status')).toContainText('Check-read permissions missing');
 await page.setViewportSize({width:390,height:844});
 expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy();
});

test('per-run manual override is included in intake',async({page})=>{
 let body:any;
 await page.route('**/v1/**',route=>{
  const path=new URL(route.request().url()).pathname;
  if(path==='/v1/model-profile')return route.fulfill({json:{catalog:modelCatalog,revision:0,selection:null}});
  if(path==='/v1/live/runs'){body=route.request().postDataJSON();return route.fulfill({status:422,json:{detail:'Fixture stopped before paid planning'}});}
  return route.fulfill({json:path.endsWith('/health')?{status:'ok'}:path.endsWith('/status')?{ready:true}:[]});
 });
 await page.goto('/');await page.getByRole('button',{name:'+ Live pilot run'}).click();
 await page.getByLabel('Merge behavior for this run',{exact:true}).selectOption('manual');
 await page.getByRole('button',{name:'Create live run',exact:true}).click();
 await expect(page.getByRole('alert')).toContainText('Fixture stopped');expect(body.merge_mode).toBe('manual');
});

test('pending auto merge can be changed to manual and confirmed merges do not claim deployment',async({page})=>{
 let run:any={id:'live-auto',mode:'live',title:'Automatic example',requirement:'Feature',criteria:['Expected behavior'],
 state:'awaiting_checks',revision:9,generation:1,budget:7,spent:5,reserved:0,cycle:0,plan:['Implement feature'],plan_digest:'plan',candidate:'a'.repeat(40),evidence:[],events:[],
 merge_policy:{mode:'automatic',revision:1},pr:{number:5,url:'https://github.com/example/task-tracker-pilot/pull/5',candidate:'a'.repeat(40)}};
 await page.route('**/v1/**',route=>{
  const path=new URL(route.request().url()).pathname;
  if(path.endsWith('/commands')){expect(route.request().postDataJSON().action).toBe('require_manual_merge');run={...run,state:'pr_opened',revision:10};return route.fulfill({json:{status:'applied'}});}
  return route.fulfill({json:path.endsWith('/health')?{status:'ok'}:path.endsWith('/status')?{ready:true}:path==='/v1/runs'?[run]:run});
 });
 await page.goto('/');
 await expect(page.getByText('Automatic merge authorized by this plan',{exact:true})).toBeVisible();
 await page.getByRole('button',{name:'Require manual merge instead'}).click();
 await expect(page.getByRole('button',{name:'Require manual merge instead'})).toHaveCount(0);
 run={...run,state:'merged',merge_result:{sha:'merge-sha'},revision:11};await page.reload();
 await expect(page.getByText('GitHub merge confirmed.',{exact:false})).toContainText('deployment status is not verified');
 await expect(page.getByText('merge-sha',{exact:true})).toBeVisible();
});

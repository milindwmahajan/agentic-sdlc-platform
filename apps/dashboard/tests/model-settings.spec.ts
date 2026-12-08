import {test,expect} from './fixtures';
import {modelCatalog} from './model-fixtures';

test('save role defaults then override one run without exposing secrets',async({page})=>{
  let selection={...modelCatalog.defaults}; let revision=0; let runBody:any=null;
  await page.route('**/v1/**',route=>{
    const path=new URL(route.request().url()).pathname;
    if(path==='/v1/model-profile') {
      if(route.request().method()==='POST') {
        const body=route.request().postDataJSON(); expect(body.expected_revision).toBe(revision);
        selection=body.selection; revision++; return route.fulfill({json:{selection,revision}});
      }
      return route.fulfill({json:{selection,revision,catalog:modelCatalog}});
    }
    if(path==='/v1/live/runs') {runBody=route.request().postDataJSON();return route.fulfill({status:503,json:{detail:'Fixture stops before dispatch'}});}
    return route.fulfill({json:path.endsWith('/health')?{status:'ok'}:path.endsWith('/status')?{ready:true}:[]});
  });
  await page.goto('/'); await page.getByRole('button',{name:'Model configuration',exact:true}).click();
  const settings=page.getByRole('region',{name:'Model configuration'});
  await settings.getByLabel('Model for Security review',{exact:true}).selectOption('second');
  await settings.getByRole('button',{name:'Save default profile'}).click();
  await expect(settings.getByRole('status')).toContainText('Default profile saved');
  expect(selection.security_review).toBe('second');
  await page.getByRole('button',{name:'+ Live pilot run'}).click();
  const form=page.locator('form.form');
  await expect(form.getByLabel('Model for Security review',{exact:true})).toHaveValue('second');
  await form.getByLabel('Model for Development & repair',{exact:true}).selectOption('second');
  await form.getByRole('button',{name:'Create live run',exact:true}).click();
  await expect(page.getByRole('alert')).toContainText('Fixture stops before dispatch');
  expect(runBody.model_selection.implementer).toBe('second'); expect(selection.implementer).toBe('first');
  await expect(page.locator('input[type="password"]')).toHaveCount(0);
  await page.setViewportSize({width:390,height:844});
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy();
});

test('revoked choices block run and stale profile save preserves edits',async({page})=>{
  await page.route('**/v1/**',route=>{
    const path=new URL(route.request().url()).pathname;
    if(path==='/v1/model-profile') return route.request().method()==='POST' ? route.fulfill({status:409,json:{detail:'Model profile changed; reload before saving'}}) : route.fulfill({json:{selection:{...modelCatalog.defaults,planner:'removed'},revision:2,catalog:modelCatalog}});
    return route.fulfill({json:path.endsWith('/health')?{status:'ok'}:path.endsWith('/status')?{ready:true}:[]});
  });
  await page.goto('/'); await page.getByRole('button',{name:'+ Live pilot run'}).click();
  await expect(page.getByRole('button',{name:'Create live run',exact:true})).toBeDisabled();
  await page.getByRole('button',{name:'Model configuration',exact:true}).click();
  const settings=page.getByRole('region',{name:'Model configuration'});
  await settings.getByLabel('Provider for Analysis & planning',{exact:true}).selectOption('openai');
  await settings.getByRole('button',{name:'Save default profile'}).click();
  await expect(settings.getByRole('status')).toContainText('Model profile changed');
  await expect(settings.getByLabel('Model for Analysis & planning',{exact:true})).toHaveValue('first');
});

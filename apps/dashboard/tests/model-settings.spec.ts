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
  await page.getByRole('button',{name:'Back to Runs'}).click();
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

test('discover provider models, add custom models and endpoints, and mix providers per role',async({page})=>{
  const options:any[]=[
    {id:'first',provider:'openai',model:'approved-model-a',available:true},
    {id:'claude-sonnet',provider:'anthropic',model:'claude-sonnet-4-6',available:true},
    {id:'gemini-flash',provider:'gemini',model:'gemini-2.5-flash',available:true}
  ];
  const endpoints:any[]=[];
  const customModels:any[]=[];
  let selection=Object.fromEntries(modelCatalog.roles.map(r=>[r,'first']));
  let revision=0;
  let probePayload:any=null;

  await page.route('**/v1/**',route=>{
    const url=new URL(route.request().url());
    const path=url.pathname;
    const method=route.request().method();
    if(path==='/v1/model-profile') {
      if(method==='POST') {
        const body=route.request().postDataJSON();
        selection=body.selection; revision++;
        return route.fulfill({json:{selection,revision}});
      }
      return route.fulfill({json:{
        selection,revision,
        catalog:{
          roles:modelCatalog.roles,
          defaults:modelCatalog.defaults,
          options,
          providers:[
            {id:'openai',label:'OpenAI',configured:true},
            {id:'anthropic',label:'Anthropic (Claude)',configured:true},
            {id:'gemini',label:'Google Gemini',configured:true},
            ...endpoints.map(ep=>({id:'openai_compatible',label:ep.display_name,configured:true,endpoint_id:ep.id,base_url:ep.base_url}))
          ],
          endpoints,
          custom_models:customModels
        }
      }});
    }
    if(path==='/v1/model-catalog/endpoints' && method==='POST') {
      const body=route.request().postDataJSON();
      endpoints.push({id:body.id,display_name:body.display_name,base_url:body.base_url,auth_required:body.auth_required});
      return route.fulfill({json:{endpoint:body}});
    }
    if(path==='/v1/model-catalog/models' && method==='POST') {
      const body=route.request().postDataJSON();
      const id=body.endpoint_id?`custom-${body.endpoint_id}-${body.model}`:`custom-${body.provider}-${body.model}`;
      const ep=endpoints.find(e=>e.id===body.endpoint_id);
      const entry={
        id,provider:body.provider,model:body.model,available:true,source:'custom',
        ...(body.endpoint_id?{endpoint_id:body.endpoint_id,endpoint_name:ep?.display_name,base_url:ep?.base_url}:{})
      };
      options.push(entry);
      customModels.push(entry);
      return route.fulfill({json:{model:entry}});
    }
    if(path==='/v1/model-catalog/probe' && method==='POST') {
      probePayload=route.request().postDataJSON();
      if(probePayload.action==='discover') {
        return route.fulfill({json:{ok:true,provider:probePayload.provider,models:['claude-opus-4-6','claude-sonnet-4-6']}});
      }
      return route.fulfill({json:{ok:true,provider:probePayload.provider,model:probePayload.model,message:`JSON compatibility verified for ${probePayload.model}`}});
    }
    return route.fulfill({json:path.endsWith('/health')?{status:'ok'}:path.endsWith('/status')?{ready:true}:[]});
  });

  await page.goto('/');
  await page.getByRole('button',{name:'Model configuration',exact:true}).click();
  const settings=page.getByRole('region',{name:'Model configuration'});

  // Free discovery on Anthropic card and one-click add of discovered claude-opus-4-6
  const anthropicCard=settings.locator('.provider-card',{hasText:'Anthropic (Claude)'});
  await anthropicCard.getByRole('button',{name:'Discover models (free)'}).click();
  await expect(settings.getByRole('status')).toContainText('Discovered 2 model(s)');
  const opusRow=settings.locator('.discovered-item',{hasText:'claude-opus-4-6'});
  await opusRow.getByRole('button',{name:'+ Add'}).click();
  await expect(settings.getByRole('status')).toContainText('Added claude-opus-4-6');

  // Register a custom OpenAI-compatible local Ollama endpoint and custom model
  await settings.getByText('Custom OpenAI-compatible endpoints (Ollama, OpenRouter, vLLM, Groq)').click();
  await settings.getByLabel('Endpoint ID').fill('ollama');
  await settings.getByLabel('Endpoint display name').fill('Local Ollama');
  await settings.getByLabel('Endpoint base URL').fill('http://127.0.0.1:11434/v1');
  await settings.getByRole('button',{name:'Save endpoint'}).click();
  await expect(settings.getByRole('status')).toContainText('Saved OpenAI-compatible endpoint ollama');

  await settings.getByText('Add custom model ID (Claude, Gemini, OpenAI, or OpenAI-compatible)').click();
  await settings.getByLabel('Custom model provider').selectOption('openai_compatible');
  await settings.getByLabel('Custom model endpoint').selectOption('ollama');
  await settings.getByLabel('Custom model ID').fill('qwen2.5-coder:32b');
  await settings.getByRole('button',{name:'Add model to catalog'}).click();
  await expect(settings.getByRole('status')).toContainText('Added qwen2.5-coder:32b');

  // Assign mixed providers across agent roles: Claude Opus for planner, Gemini Flash for implementer, Ollama for code review
  await settings.getByLabel('Provider for Analysis & planning',{exact:true}).selectOption('anthropic');
  await settings.getByLabel('Model for Analysis & planning',{exact:true}).selectOption('custom-anthropic-claude-opus-4-6');
  await settings.getByLabel('Provider for Development & repair',{exact:true}).selectOption('gemini');
  await settings.getByLabel('Model for Development & repair',{exact:true}).selectOption('gemini-flash');
  await settings.getByLabel('Provider for Code review',{exact:true}).selectOption('openai_compatible');
  await settings.getByLabel('Model for Code review',{exact:true}).selectOption('custom-ollama-qwen2.5-coder:32b');
  await settings.getByRole('button',{name:'Save default profile'}).click();
  await expect(settings.getByRole('status')).toContainText('Default profile saved');
  expect(selection.planner).toBe('custom-anthropic-claude-opus-4-6');
  expect(selection.implementer).toBe('gemini-flash');
  expect(selection.code_review).toBe('custom-ollama-qwen2.5-coder:32b');
  await expect(settings.locator('.role-fitness-hint')).toHaveCount(1);
  await expect(settings.locator('.role-fitness-hint')).toContainText('Lightweight model selected for a coding or review role');
  await settings.getByLabel('Provider for Analysis & planning',{exact:true}).selectOption('gemini');
  await settings.getByLabel('Model for Analysis & planning',{exact:true}).selectOption('gemini-flash');
  await expect(settings.locator('.role-fitness-hint')).toHaveCount(1);

  // Security invariants & desktop/mobile responsive layout checks
  await expect(page.locator('input[type="password"]')).toHaveCount(0);
  await page.setViewportSize({width:1440,height:1000});
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy();
  await page.setViewportSize({width:390,height:844});
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy();
});


import {test, expect} from './fixtures';
import {modelCatalog} from './model-fixtures';

test('review a detected workspace, save role and call settings, preserve global defaults', async ({page}) => {
  let project:any={slug:'example/task-tracker-pilot',display_name:'Pilot',status:'ready',revision:1,
    default_branch:'main',allowed_paths:['src/**'],protected_paths:[],stack_adapter:'python-pytest-ruff'};
  let writes=0;
  await page.route('**/v1/**',route=>{
    const req=route.request(), path=new URL(req.url()).pathname;
    if(path==='/v1/model-profile')return route.fulfill({json:{catalog:modelCatalog,revision:2,
      selection:project.model_selection??modelCatalog.defaults,global_selection:modelCatalog.defaults,
      project_override:project.model_selection?project.slug:undefined}});
    if(path==='/v1/repositories/discover')return route.fulfill({json:{head_sha:'1234567890',candidates:[
      {workspace_root:'services/web',stack_adapter:'node-typescript',markers:['package.json']}
    ]}});
    if(path==='/v1/repositories'){
      if(req.method()==='PUT'){
        project={...req.postDataJSON(),status:'draft',revision:2};
        writes++;
        return route.fulfill({json:project});
      }
      return route.fulfill({json:[project]});
    }
    return route.fulfill({json:path.endsWith('/health')?{status:'ok'}:path.endsWith('/status')?{ready:true}:[]});
  });
  await page.goto('/');
  await page.getByRole('button',{name:'Repositories',exact:true}).click();
  await page.getByRole('button',{name:/Pilot · ready/}).click();
  await page.getByRole('button',{name:'Scan repository'}).click();
  await page.getByRole('button',{name:/Use Node/}).click();
  expect(writes).toBe(0);
  await expect(page.getByLabel('Repository execution stack')).toHaveValue('node-typescript');
  await page.getByLabel('Project model profile').selectOption('project');
  await page.getByLabel('Run budget in USD').fill('10.259');
  await expect(page.getByRole('button',{name:'Save repository draft'})).toBeDisabled();
  await page.getByLabel('Run budget in USD').fill('10.25');
  await page.getByLabel('Execution calls per run').selectOption('6');
  await page.getByLabel('Model for Security review',{exact:true}).selectOption('second');
  await page.getByRole('button',{name:'Save repository draft'}).click();
  await expect.poll(()=>writes).toBe(1);
  expect(project.run_budget_cents).toBe(1025);
  expect(project.execution_call_limit).toBe(6);
  expect(project.workspace_root).toBe('services/web');
  expect(project.allowed_paths).toContain('services/web/src/**');
  expect(project.model_selection.security_review).toBe('second');
  await page.getByRole('button',{name:'Model configuration',exact:true}).click();
  await expect(page.getByText(/This page edits global defaults/)).toBeVisible();
  await expect(page.getByLabel('Model for Security review',{exact:true})).toHaveValue('first');
  await page.getByText(/Custom OpenAI-compatible endpoints/).click();
  await page.getByRole('button',{name:'Ollama template'}).click();
  await expect(page.getByLabel('Endpoint base URL')).toHaveValue('http://host.docker.internal:11434/v1');
  await expect(page.getByText(/No API key will be sent/)).toBeVisible();
  await page.getByRole('button',{name:'OpenRouter template'}).click();
  await expect(page.getByText('LIVE_COMPAT_OPENROUTER_API_KEY')).toBeVisible();
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy();
});

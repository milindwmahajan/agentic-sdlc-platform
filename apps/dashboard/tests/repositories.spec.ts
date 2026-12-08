import {test,expect} from './fixtures';
async function fixture(page:any){
 let items:any[]=[{slug:'example/task-tracker-pilot',display_name:'Existing pilot',default_branch:'main',status:'ready',revision:1,allowed_paths:['src/**'],protected_paths:[],stack_adapter:'python-pytest-ruff',test_command:['pytest','tests'],lint_command:['ruff','check','.'],merge_mode:'manual'}];
 let profiles:any[]=[];
 await page.route('**/v1/**',async(route:any)=>{
  const path=new URL(route.request().url()).pathname,method=route.request().method();
  if(path==='/v1/repositories'&&method==='GET')return route.fulfill({json:items});
  if(path==='/v1/repositories'&&['POST','PUT'].includes(method)){const b=route.request().postDataJSON();const value={...b,status:'draft',revision:(b.expected_revision||0)+1,doctor:null};items=[...items.filter(i=>i.slug!==b.slug),value];return route.fulfill({status:method==='POST'?201:200,json:value});}
  if(path==='/v1/repositories/preflight'){const b=route.request().postDataJSON();expect(b.baseline).toBe(true);const value={...items.find(i=>i.slug===b.slug),revision:b.expected_revision+1,status:'ready',doctor:{ready:true,head_sha:'a'.repeat(40),message:'Offline baseline passed',capabilities:[{name:'Contents read',required:true,status:'verified'},{name:'Issues write',required:false,status:'unverified',message:'Optional publishing capability'}],baseline:[{kind:'unit_tests',status:'passed',tests:4,summary:'4 passed'}]}};items=items.map(i=>i.slug===b.slug?value:i);return route.fulfill({json:value});}
  if(path==='/v1/repositories/disable'){const b=route.request().postDataJSON();const value={...items.find(i=>i.slug===b.slug),revision:b.expected_revision+1,status:'disabled'};items=items.map(i=>i.slug===b.slug?value:i);return route.fulfill({json:value});}
  profiles.push(route.request().headers()['x-sdlc-repository']);
  return route.fulfill({json:path.endsWith('/health')?{status:'ok'}:path.endsWith('/status')?{ready:false,reason:'No live models used'}:[]});
 });
 await page.goto('/');await page.getByRole('button',{name:'Repositories',exact:true}).click();
 return ()=>profiles;
}
test('onboard, preflight, select and bind API requests to ready repository',async({page})=>{
 const profiles=await fixture(page);
 await page.getByRole('button',{name:'Onboard repository',exact:true}).click();
 await page.getByLabel('GitHub repository slug').fill('team/python-app');await page.getByLabel('Repository display name').fill('Python app');
 await page.getByRole('button',{name:'Save repository draft'}).click();await expect(page.getByText('Python app · draft · v1',{exact:true})).toBeVisible();
 await page.getByRole('button',{name:'Run Preflight Check'}).click();await expect(page.getByText('Offline baseline passed',{exact:true})).toBeVisible();
 await expect(page.getByRole('region',{name:'Repository capability matrix'})).toContainText('unverified');
 await page.setViewportSize({width:390,height:844});expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy();
 await page.getByLabel('Active repository',{exact:true}).selectOption('team/python-app');
 await expect(page.getByLabel('Active repository',{exact:true})).toHaveValue('team/python-app');
 expect(profiles()).toContain('team/python-app');
});
test('editing invalidates preflight and requires saving before checking again',async({page})=>{
 await fixture(page);await page.getByRole('button',{name:'Existing pilot · ready · v1'}).click();
 await page.getByLabel('Repository default branch').fill('develop');
 await expect(page.getByRole('button',{name:'Run Preflight Check'})).toBeDisabled();
 await page.getByRole('button',{name:'Save repository draft'}).click();
 await expect(page.getByText('Existing pilot · draft · v2',{exact:true})).toBeVisible();
 await page.getByRole('button',{name:'Run Preflight Check'}).click();
 await expect(page.getByText('Existing pilot · ready · v3',{exact:true})).toBeVisible();
 await page.getByRole('button',{name:'Disable repository'}).click();
 await expect(page.getByText('Existing pilot · disabled · v4',{exact:true})).toBeVisible();
});
test('onboarding exposes fixed presets and fits mobile',async({page})=>{
 await page.setViewportSize({width:390,height:844});await fixture(page);
 await expect(page.getByText(/Shell commands are not accepted/)).toBeVisible();
 await expect(page.getByRole('textbox',{name:'test_command'})).toHaveCount(0);
 expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy();
});
test('Node onboarding selects bounded commands and distinguishes type checking',async({page})=>{
 await fixture(page);
 await page.getByLabel('Repository execution stack').selectOption('node-typescript');
 await expect(page.getByText(/node --test; node --check or tsc --noEmit/)).toBeVisible();
 await page.getByLabel('Node verification preset').selectOption('tsc');
 await page.getByLabel('GitHub repository slug').fill('team/node-app');
 await page.getByLabel('Repository display name').fill('Node service');
 const saved=page.waitForRequest(r=>r.url().endsWith('/v1/repositories')&&r.method()==='POST');
 await page.getByRole('button',{name:'Save repository draft'}).click();
 const request=await saved;
 expect(request.postDataJSON()).toMatchObject({stack_adapter:'node-typescript',test_command:['node','--test'],lint_command:['tsc','--noEmit']});
 await page.getByRole('button',{name:'Run Preflight Check'}).click();
 await expect(page.getByText('Node service · ready · v2',{exact:true})).toBeVisible();
});

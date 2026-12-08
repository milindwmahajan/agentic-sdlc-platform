import {test,expect} from './fixtures';
async function fixture(page:any,state="awaiting_plan_approval"){
 const run={id:'design-run',title:'Improve request validation',requirement:'Validate input before creating work.',criteria:['Invalid input leaves state unchanged'],state,revision:2,generation:1,budget:20,spent:0,reserved:0,cycle:0,plan:['Inspect validation boundaries','Add independent regression tests'],plan_digest:'design-plan',candidate:null,evidence:[],events:[]};
 await page.route('**/v1/**',async(route:any)=>{
  const path=new URL(route.request().url()).pathname;
  const value=path==='/v1/runs'?Array.from({length:50},(_,i)=>({...run,id:i===0?'design-run':`design-${i}`,title:i===0?run.title:`Historical workflow ${i}`})):path.startsWith('/v1/runs/')?run:path==='/v1/health'?{status:'ok'}:path==='/v1/live/status'?{ready:false,reason:'Configure locally'}:[];
  await route.fulfill({json:value});
 });
 await page.goto('/');
}
test('theme switches instantly, persists through reload and remains keyboard accessible',async({page})=>{
 await fixture(page);
 await expect(page.locator('html')).toHaveAttribute('data-theme','light');
 const toggle=page.getByRole('button',{name:'Switch to dark theme'});
 await toggle.focus();await page.keyboard.press('Enter');
 await expect(page.locator('html')).toHaveAttribute('data-theme','dark');
 await page.reload();await expect(page.locator('html')).toHaveAttribute('data-theme','dark');
 await page.getByRole('button',{name:'Switch to light theme'}).click();
 await expect(page.locator('html')).toHaveAttribute('data-theme','light');
});
test('sidebar switches focused workspaces and returns to the selected run',async({page})=>{
 await fixture(page);
 await page.getByRole('button',{name:'Repositories',exact:true}).click();
 await expect(page.getByRole('heading',{name:'Repositories & Repo Doctor'})).toBeVisible();
 await expect(page.locator('.workbench')).toHaveCount(0);
 await page.getByRole('button',{name:'System health',exact:true}).click();
 await expect(page.getByRole('region',{name:'System Health & Operations'})).toBeVisible();
 await expect(page.getByRole('heading',{name:'Repositories & Repo Doctor'})).toHaveCount(0);
 await page.getByRole('button',{name:'Back to Runs'}).click();
 await expect(page.locator('.run-title')).toHaveText('Improve request validation');
 await expect(page.getByRole('region',{name:'System Health & Operations'})).toHaveCount(0);
 await page.getByRole('button',{name:'Manage Repositories',exact:true}).click();
 await expect(page.getByRole('heading',{name:'Repositories & Repo Doctor'})).toBeVisible();
});
test('shell geometry, internal run scrolling and reduced-motion respect viewport',async({page})=>{
 await fixture(page);
 const width=page.viewportSize()!.width;
 expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy();
 if(width>860){
  const geometry=await page.locator('aside').evaluate(el=>({position:getComputedStyle(el).position,height:el.getBoundingClientRect().height,viewport:innerHeight}));
  expect(geometry.position).toBe('sticky');expect(Math.abs(geometry.height-geometry.viewport)).toBeLessThan(2);
  const list=await page.locator('.run-list').evaluate(el=>({scroll:el.scrollHeight,client:el.clientHeight,position:getComputedStyle(el).position}));
  expect(list.scroll).toBeGreaterThan(list.client);expect(list.position).toBe('sticky');
  await page.evaluate(()=>window.scrollTo(0,400));
  expect(await page.locator('aside').evaluate(el=>el.getBoundingClientRect().top)).toBe(0);
 }else{
  expect(await page.getByRole('navigation',{name:'Main navigation'}).evaluate(el=>el.getBoundingClientRect().height)).toBeLessThan(75);
 }
 await page.emulateMedia({reducedMotion:'reduce'});
 expect(await page.locator('.nav').first().evaluate(el=>getComputedStyle(el).transitionDuration)).toBe('0s');
});
test('semantic text colors meet AA contrast against their theme surfaces',async({page})=>{
 await fixture(page);
 for(const theme of ['light','dark']){
  if(theme==='dark')await page.getByRole('button',{name:'Switch to dark theme'}).click();
  const pairs=await page.evaluate(()=>{
   const css=getComputedStyle(document.documentElement);
   const lum=(name:string)=>{const color=css.getPropertyValue(name).trim();const rgb=color.slice(1).match(/.{2}/g)!.map(v=>parseInt(v,16)/255).map(v=>v<=.04045?v/12.92:((v+.055)/1.055)**2.4);return rgb[0]*.2126+rgb[1]*.7152+rgb[2]*.0722;};
   return [['--ink','--surface'],['--muted','--surface'],['--attention','--attention-soft'],['--success','--success-soft'],['--danger','--danger-soft'],['--running','--running-soft'],['--primary-ink','--primary-button'],['--primary-hover-ink','--primary-hover'],['--sidebar-muted','--sidebar']].map(([fg,bg])=>{const a=lum(fg),b=lum(bg);return {fg,ratio:(Math.max(a,b)+.05)/(Math.min(a,b)+.05)};});
  });
  for(const pair of pairs)expect(pair.ratio,`${theme}: ${pair.fg}`).toBeGreaterThanOrEqual(4.5);
 }
});

test('merged runs show every workflow step completed',async({page})=>{
 await fixture(page,'pr_merged');
 await expect(page.locator('.stages .done')).toHaveCount(5);
 await expect(page.locator('.stages [aria-current="step"]')).toHaveCount(0);
});

test('left menu toggles visibility, persists through reload and remains keyboard accessible',async({page})=>{
 await fixture(page);
 const sidebar=page.locator('aside');
 await expect(sidebar).toBeVisible();
 const hideBtn=page.getByRole('button',{name:'Hide left menu'});
 await expect(hideBtn).toHaveAttribute('aria-expanded','true');
 await hideBtn.click();
 await expect(sidebar).toBeHidden();
 const showBtn=page.getByRole('button',{name:'Show left menu'});
 await expect(showBtn).toHaveAttribute('aria-expanded','false');
 expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy();
 await page.reload();
 await expect(sidebar).toBeHidden();
 await showBtn.focus();
 await page.keyboard.press('Enter');
 await expect(sidebar).toBeVisible();
 await expect(page.getByRole('button',{name:'Hide left menu'})).toHaveAttribute('aria-expanded','true');
});

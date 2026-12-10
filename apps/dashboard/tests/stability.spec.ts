import {test,expect} from './fixtures';

test('backlog loads older pages, searches the server and keeps pages during refresh',async({page})=>{
 const ticket=(id:string)=>({id,revision:1,state:'draft',draft:{title:`Ticket ${id}`,requirement:'A testable change',acceptance_criteria:['Expected behavior'],out_of_scope:'',dependencies:'',constraints:'',questions:[]},readiness:{ready:true,status:'Ready',reasons:[]}});
 let polls=0;
 await page.route('**/v1/**',async route=>{
  const url=new URL(route.request().url());
  if(url.pathname==='/v1/backlog'){
   const query=url.searchParams.get('q');const cursor=url.searchParams.get('cursor');polls++;
   return route.fulfill({json:{items:query?[ticket('oldest')]:cursor?[ticket('older')]:[ticket('recent')],page:{total:query?1:2,has_more:!query&&!cursor,next_cursor:!query&&!cursor?'next':null},jobs:[],sessions:[],publish_capability:{status:'not_verified'}}});
  }
  return route.fulfill({json:url.pathname.endsWith('/health')?{status:'ok'}:url.pathname.endsWith('/status')?{ready:false}:[]});
 });
 await page.goto('/');await page.getByRole('button',{name:'Backlog',exact:true}).click();
 await page.getByRole('button',{name:'Load older tickets'}).click();
 await expect(page.getByRole('button',{name:'Ticket older · draft · v1'})).toBeVisible();
 await expect.poll(()=>polls,{timeout:8000}).toBeGreaterThan(2);
 await expect(page.getByRole('button',{name:'Ticket older · draft · v1'})).toBeVisible();
 await page.getByRole('searchbox',{name:'Search backlog tickets'}).fill('oldest');
 await expect(page.getByRole('button',{name:'Ticket oldest · draft · v1'})).toBeVisible();
 await expect(page.getByRole('button',{name:'Ticket recent · draft · v1'})).toHaveCount(0);
 expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy();
});

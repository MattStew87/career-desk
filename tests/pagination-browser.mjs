import {fixturePort, waitForDashboard} from './fixture.mjs';
import {chromium,expect} from '@playwright/test';
import {spawn} from 'node:child_process';
import {mkdir} from 'node:fs/promises';
import path from 'node:path';
const root=process.cwd(),directory=path.join(root,'.test-output','pagination-ui-'+Date.now()),port=await fixturePort();
await mkdir(directory,{recursive:true});
const server=spawn(path.join(root,'.venv/bin/python'),['-B','-c',`
import sys,uvicorn
from pathlib import Path
from app.api import create_app
from app import networking as n
app=create_app(Path(sys.argv[1]),run_worker=False,bootstrap=False)
s=app.state.store
s.set('networking_installed',True)
s.set('preferences',{'paused':True})
for i in range(220):
 jid,_=s.upsert_job({'company':'Example','title':f'Engineer {i}','status':'applied' if i<110 else 'review','description':'Preserved full job description. '*1000,'notes':f'Saved note {i}'})
 s.update_job(jid,fit={'score':85,'networking':{'score':81}},submission_state='confirmed' if i<110 else 'none')
n.add_person(s,{'name':'Example Contact','url':'https://example.com/person','sources':[]},job_id=jid)
s.update_job(jid,status='matched',fit={'score':85,'decision':'match','networking':{'score':81}})
n.hold_for_contact(s,jid)
# Include one legacy hold without a networking score.
jid,_=s.upsert_job({'company':'Legacy','title':'Pending networking','status':'matched'})
s.update_job(jid,fit={'score':80,'decision':'match'})
n.hold_for_contact(s,jid)
qid,_=s.upsert_job({'company':'Question Company','title':'Engineer','status':'needs_you'})
s.task('browser','Answer needed','Describe remote work?',qid,details={'question':'Describe remote work?'})
closed,_=s.upsert_job({'company':'Closed employer','title':'Old Engineer','status':'rejected'})
pid,_=n.add_person(s,{'name':'Past Contact','url':'https://example.com/past'},job_id=closed)
s.execute("UPDATE person SET notes=?,status='closed' WHERE id=?",('Retained history',pid))
uvicorn.run(app,host='127.0.0.1',port=int(sys.argv[2]))
`,directory,String(port)],{cwd:root,stdio:['ignore','ignore','pipe']});
let stderr='';server.stderr.on('data',b=>stderr+=b);let browser;
try{
 await waitForDashboard(server,port);
 browser=await chromium.launch({executablePath:'/usr/bin/google-chrome',headless:true});
 const page=await browser.newPage({viewport:{width:1440,height:1000}}),errors=[],requests=[];
 page.on('pageerror',e=>errors.push(e.message));page.on('request',r=>requests.push(r.url()));
 await page.goto(`http://127.0.0.1:${port}`);
 await page.getByLabel('Dashboard password').fill('pagination-test-password');await page.getByLabel('Confirm password').fill('pagination-test-password');await page.getByRole('button',{name:'Create workspace'}).click();
 await page.getByRole('link',{name:'Applications',exact:true}).click();
 await expect(page.locator('.job-row')).toHaveCount(50);

 const turnPage=async direction=>{
   await page.evaluate(()=>window.scrollTo(0,document.documentElement.scrollHeight));
   const button=page.getByRole('button',{name:direction+' applications',exact:true});
   await expect(button).toBeInViewport({ratio:1});
   const row=await page.locator('.job-row').last().boundingBox();
   const next=await page.getByRole('button',{name:'Next applications',exact:true}).boundingBox();
   const count=await page.locator('.list-foot').boundingBox();
   expect(Math.abs(next.x+next.width-row.x-row.width)).toBeLessThan(10);
   expect(Math.abs(count.x-row.x)).toBeLessThan(10);
   expect(Math.abs(count.y+count.height/2-next.y-next.height/2)).toBeLessThan(4);
   await page.screenshot({path:path.join(directory,'footer-'+direction+'-'+page.viewportSize().width+'.png')});
   await button.click();
 };
 const expectFirstVisible=async()=>{
   const row=page.locator('.job-row').first();
   await expect(row).toBeInViewport({ratio:1,timeout:1000});
   expect((await row.boundingBox()).y).toBeGreaterThanOrEqual(await page.locator('.topbar').evaluate(el=>el.getBoundingClientRect().bottom));
 };
 await page.route('**/api/jobs?*offset=50',route=>route.fulfill({status:503,json:{detail:'Page unavailable'}}),{times:1});
 await turnPage('Next');
 await expect(page.getByRole('alert')).toContainText('Page unavailable');
 await expect(page.locator('.list-foot')).toContainText('1–50 of 223');
 await expect(page.locator('.job-row')).toHaveCount(50);
 await expect(page.getByRole('alert')).toBeInViewport();
 for(const width of [1440,390]){
   await page.setViewportSize({width,height:844});
   const first=await page.locator('.job-row').first().innerText();
   await turnPage('Next');
   await expect(page.locator('.list-foot')).toContainText('51–100 of 223');
   expect(await page.locator('.job-row').first().innerText()).not.toBe(first);
   await expectFirstVisible();
   let resume;
   const refresh=new Promise(resolve=>{resume=resolve});
   await page.route('**/api/jobs?*offset=0',async route=>{await refresh;await route.continue()},{times:1});
   const reloaded=page.waitForResponse('**/api/jobs?*offset=0');
   await turnPage('Previous');
   await expect(page.locator('.list-foot')).toContainText('1–50 of 223');
   await expect(page.locator('.job-row').first()).toHaveText(first,{useInnerText:true});
   await expectFirstVisible();
   const middle=page.locator('.job-row').nth(25);
   const position=await middle.evaluate(el=>{el.scrollIntoView({block:'center'});return scrollY});
   resume();
   await (await reloaded).finished();
   await middle.click();
   await expect(page.getByRole('dialog')).toBeVisible();
   await page.getByRole('button',{name:'Close',exact:true}).last().click();
   await expect(page.getByRole('dialog')).toHaveCount(0);
   expect(await page.evaluate(()=>scrollY)).toBe(position);
 }
 await page.setViewportSize({width:1440,height:900});
 const groups=page.getByRole('group',{name:'Application groups'});
 await page.route('**/api/jobs?*',async route=>{if(new URL(route.request().url()).searchParams.get('group')==='applied')await new Promise(r=>setTimeout(r,350));await route.continue().catch(()=>{});});
 await groups.locator('[data-status="applied"]').click();await groups.locator('[data-status="review"]').click();
 await expect(page.locator('.job-row').first()).toContainText('Review');
 await page.waitForTimeout(450);await expect(page.locator('.job-row').first()).toContainText('Review');
 await groups.locator('[data-status="networking_hold"]').click();
 await expect(page.locator('.job-row')).toHaveCount(2);
 await expect(page.locator('.job-row').filter({hasText:'Legacy'})).toContainText('No networking score');
 await expect(page.locator('.job-row').filter({hasText:'Example'})).toContainText('81/100 networking');
 await groups.locator('[data-status="review"]').click();
 await page.getByRole('button',{name:'Next applications',exact:true}).click();
 await page.getByLabel('Search applications').fill('Saved note 117');
 await expect(page.locator('.job-row')).toHaveCount(1);await expect(page.locator('.list-foot')).toContainText('1–1 of 1');
 await page.locator('.job-row').click();await expect(page.getByRole('dialog')).toContainText('Preserved full job description.');
 await page.getByRole('button',{name:'Close',exact:true}).last().click();
 for(const width of [1440,390]){await page.setViewportSize({width,height:900});expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);await page.screenshot({path:path.join(directory,`applications-${width}.png`)});}
 expect(requests.filter(u=>new URL(u).pathname==='/api/jobs').every(u=>new URL(u).searchParams.get('paged')==='true')).toBe(true);
 expect(requests.filter(u=>new URL(u).pathname==='/api/state').every(u=>new URL(u).searchParams.has('scope'))).toBe(true);
 expect(requests.filter(u=>new URL(u).pathname==='/api/jobs').every(u=>new URL(u).searchParams.get('view')==='summary')).toBe(true);
 await page.getByRole('button',{name:'Toggle navigation'}).click();
 const before=requests.length;await page.getByRole('link',{name:'People',exact:true}).click();
 await page.getByRole('tab',{name:'Job contacts',exact:true}).click();
 await expect(page.getByRole('button',{name:/Example Contact/})).toBeVisible();
 expect(requests.slice(before).filter(u=>new URL(u).pathname==='/api/jobs')).toEqual([]);
 await expect(page.getByRole('button',{name:/Past Contact/})).toHaveCount(0);
 const peopleSearch=page.getByLabel('Search people');
 const startFilter=requests.length;
 await peopleSearch.fill('not in directory');
 await expect(page.getByText('No matching contacts')).toBeVisible();
 await peopleSearch.fill('EXAMPLE');
 await expect(page.getByRole('button',{name:/Example Contact/})).toBeVisible();
 await peopleSearch.fill('');
 expect(requests.slice(startFilter).filter(u=>new URL(u).pathname==='/api/people')).toEqual([]);
 await page.route('**/api/people?*',async route=>{if(new URL(route.request().url()).searchParams.get('group')!=='jobs')await new Promise(r=>setTimeout(r,600));await route.continue().catch(()=>{});});
 await page.getByRole('tab',{name:'Past job contacts',exact:true}).click();
 await page.getByRole('tab',{name:'Job contacts',exact:true}).click();
 await expect(page.getByRole('button',{name:/Example Contact/})).toBeVisible();
 await page.waitForTimeout(700);
 await expect(page.getByRole('button',{name:/Past Contact/})).toHaveCount(0);
 await page.getByRole('tab',{name:'Past job contacts',exact:true}).click();
 await expect(page.getByRole('button',{name:/Past Contact/})).toBeVisible();
 await expect(page.getByRole('button',{name:/Example Contact/})).toHaveCount(0);
 await page.goto(`http://127.0.0.1:${port}/#settings/review`);
 await expect(page.getByRole('heading',{name:'Job preferences',exact:true})).toBeVisible();
 await expect(page.getByRole('link',{name:'Automation'})).toHaveCount(0);
 const saved=async()=>page.evaluate(()=>fetch('/api/state?scope=settings/preferences').then(r=>r.json()).then(s=>s.preferences));
 const beforeSave=await saved();
 await page.getByRole('button',{name:'Save preferences'}).click();
 await expect(page.getByText('Preferences saved',{exact:true})).toBeVisible();
 await expect(page.locator('.toast')).toHaveCSS('pointer-events','none');
 expect(await saved()).toEqual(beforeSave);
 expect(errors).toEqual([]);console.log('Pagination, rapid filter cancellation, search reset, detail preservation, scoped requests and desktop/mobile passed:',directory);
}finally{await browser?.close();server.kill('SIGTERM');if(server.exitCode===null)await new Promise(r=>server.once('exit',r));if(stderr.includes('Traceback'))console.error(stderr);}

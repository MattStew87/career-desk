import {chromium,expect} from '@playwright/test';
import {spawn} from 'node:child_process';
import {mkdir} from 'node:fs/promises';
import path from 'node:path';
const root=process.cwd(),directory=path.join(root,'.test-output','pagination-ui-'+Date.now()),port=18779;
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
 for(let i=0;i<80;i++){try{if((await fetch(`http://127.0.0.1:${port}/api/health`)).ok)break}catch{}await new Promise(r=>setTimeout(r,100))}
 browser=await chromium.launch({executablePath:'/usr/bin/google-chrome',headless:true});
 const page=await browser.newPage({viewport:{width:1440,height:1000}}),errors=[],requests=[];
 page.on('pageerror',e=>errors.push(e.message));page.on('request',r=>requests.push(r.url()));
 await page.goto(`http://127.0.0.1:${port}`);
 await page.getByLabel('Dashboard password').fill('pagination-test-password');await page.getByLabel('Confirm password').fill('pagination-test-password');await page.getByRole('button',{name:'Create workspace'}).click();
 await page.getByRole('link',{name:'Applications',exact:true}).click();
 await expect(page.locator('.job-row')).toHaveCount(50);
 const first=await page.locator('.job-row').first().innerText();
 await page.getByRole('button',{name:'Next applications',exact:true}).click();
 await expect(page.locator('.list-foot')).toContainText('51–100 of 223');
 expect(await page.locator('.job-row').first().innerText()).not.toBe(first);
 await page.getByRole('button',{name:'Previous applications',exact:true}).click();
 await expect(page.locator('.job-row').first()).toHaveText(first,{useInnerText:true});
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
 await expect(page.getByRole('button',{name:/Example Contact/})).toBeVisible();
 expect(requests.slice(before).filter(u=>new URL(u).pathname==='/api/jobs')).toEqual([]);
 await expect(page.getByRole('button',{name:/Past Contact/})).toHaveCount(0);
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
 const uncapped=page.getByRole('checkbox',{name:'Temporarily remove daily grading and application caps'});
 await uncapped.check();await expect(page.getByLabel('Maximum applications per day',{exact:true})).toBeDisabled();
 await page.getByRole('button',{name:'Save automation settings',exact:true}).click();
 await expect(page.getByText('Preferences saved',{exact:true})).toBeVisible();
 await page.reload();await expect(uncapped).toBeChecked();
 await uncapped.uncheck();await page.getByRole('button',{name:'Save automation settings',exact:true}).click();
 await expect(page.getByLabel('Maximum applications per day',{exact:true})).toBeEnabled();
 expect(errors).toEqual([]);console.log('Pagination, rapid filter cancellation, search reset, detail preservation, scoped requests and desktop/mobile passed:',directory);
}finally{await browser?.close();server.kill('SIGTERM');if(server.exitCode===null)await new Promise(r=>server.once('exit',r));if(stderr.includes('Traceback'))console.error(stderr);}

import {chromium,expect} from '@playwright/test';
import {spawn,execFileSync} from 'node:child_process';
import {mkdir} from 'node:fs/promises';
import path from 'node:path';
const root=process.cwd(),port=18776,url=`http://127.0.0.1:${port}`,directory=path.join(root,'.test-output',`overview-${Date.now()}`);
await mkdir(directory,{recursive:true});
execFileSync(path.join(root,'.venv/bin/python'),['-c',`
from pathlib import Path
import sys
from app.store import Store,now
from app import networking as n,contact_email
s=Store(Path(sys.argv[1]));s.set('profile',{'name':'Example Candidate'});s.set('preferences',{'paused':True,'daily_volume_uncapped':True})
j,_=s.upsert_job({'company':'Example Co','title':'Software Engineer','status':'matched','description':'Build useful systems.'})
s.update_job(j,fit={'decision':'match','score':85,'networking':{'score':90},'summary':'Useful match','concerns':['Some unknown hours']})
s.set('networking_installed',True);n.ensure(s,j)
p,_=n.add_person(s,{'name':'Ada Example','company':'Example Co','role':'Hiring manager','url':'https://example.org/ada','sources':[{'url':'https://example.org/ada','quote':'Ada Example leads the team.'}]},j)
s.execute("UPDATE networking_job SET state='held',held_at=? WHERE job_id=?",(now(),j))
contact_email.save(s,p,{'address':'ada@example.org','source_url':'https://example.org/ada','quote':'Ada Example contact'})
s.execute('INSERT INTO outreach_draft VALUES(?,?,?,?)',(p,j,'Hello Ada, I would like to discuss this role.',now()))
s.execute('INSERT INTO message VALUES(?,?,?,?,?,?,?,?,?,?)',('call-message','call-thread','recruiter@example.org','Call with Example Recruiter','A short introductory call.',now(),j,'interview','{}',1))
s.task('interview','Call with Example Recruiter','Discuss role',j,due=now()+86400,details={'message_id':'call-message'})
from app.answers import save_clean
save_clean(s,'Would you relocate outside approved areas where only remote work is acceptable?','No')
for title in ('First role','Second role'):
 role,_=s.upsert_job({'company':'Sample Company','title':title,'status':'needs_you','location':'Remote'})
 s.task('browser','Answer needed','',role,details={'question':'Have you used a hosted repository?'})
third,_=s.upsert_job({'company':'Sample Company','title':'Writing role','status':'needs_you','location':'Remote'})
s.task('browser','Answer needed','',third,details={'question':'Describe a project.'})
s.set('application_drain',{'enabled':True,'completed_at':1})
s.set('worker_heartbeat',now())
s.set('worker_lanes',[{'kind':'apply','company':'Example Co'},{'kind':'evaluate','company':'Sample Company'},{'kind':'evaluate','company':'Sample Company'}])
s.set('fixture_job',j);s.set('fixture_person',p)
`,directory]);
const server=spawn(path.join(root,'.venv/bin/python'),['-c',`
from pathlib import Path
import sys,uvicorn
from app.api import create_app
app=create_app(Path(sys.argv[1]),run_worker=False,bootstrap=False)
import asyncio
from unittest.mock import AsyncMock
app.state.ai.decide=AsyncMock(return_value={'answer':'I built a website.'})
@app.post('/api/test/complete-answer')
async def complete():
 run=app.state.store.claim(('answer',))
 assert run
 await app.state.worker.perform(run)
 app.state.store.finish(run['id'])
 return {'ok':True}
app.router.routes.insert(0,app.router.routes.pop())  # Test route before the static frontend mount.
uvicorn.run(app,host='127.0.0.1',port=int(sys.argv[2]))
`,directory,String(port)],{cwd:root,stdio:['ignore','pipe','pipe']});
let output='',browser;server.stderr.on('data',b=>output=(output+b).slice(-3000));
try{
 for(let i=0;i<60;i++){try{if((await fetch(url+'/api/health')).ok)break}catch{}await new Promise(r=>setTimeout(r,200))}
 browser=await chromium.launch({executablePath:'/usr/bin/google-chrome',headless:true});
 const page=await browser.newPage({viewport:{width:1440,height:1000}}),errors=[];page.on('pageerror',e=>errors.push(e.message));
 await page.goto(url);await page.getByLabel('Dashboard password',{exact:true}).fill('overview-test-password');await page.getByLabel('Confirm password',{exact:true}).fill('overview-test-password');await page.getByRole('button',{name:'Create workspace'}).click();
 await expect(page.getByRole('heading',{name:'Your search at a glance'})).toBeVisible();
 await expect(page.getByRole('heading',{name:'Pipeline',exact:true})).toBeVisible();await expect(page.getByRole('heading',{name:'Today’s usage'})).toBeVisible();
 await expect(page.getByRole('heading',{name:'Running now'})).toBeVisible();
 await expect(page.locator('.run-live')).toHaveText('3 active');
 await expect(page.locator('.running-now li strong')).toHaveText(['Applying','Grading']);
 await expect(page.locator('.run-detail')).toHaveText(['Example Co','Sample Company × 2']);
 const aligned=async()=>expect(await page.locator('.run-icon').evaluateAll(items=>new Set(items.map(el=>el.getBoundingClientRect().left)).size)).toBe(1);
 await aligned();
 await expect(page.locator('.overview-usage dd')).toHaveText(['0 / ∞','0 / ∞','0 / ∞']);
 await expect(page.getByText('What is waiting',{exact:true})).toHaveCount(0);
 await expect(page.locator('.overview-usage dt')).toHaveText(['Grading','Application attempts','Confirmed applications']);
 for(const name of ['Add job','Add person','Snooze','Archive'])await expect(page.getByRole('button',{name,exact:true})).toHaveCount(0);
 await expect(page.getByText('Call with Example Recruiter',{exact:true})).toHaveCount(0);
 await page.screenshot({path:path.join(directory,'today.png'),fullPage:true});
 await page.getByRole('link',{name:'View applications →'}).click();await page.getByRole('button').filter({hasText:'Software Engineer'}).first().click();
 await expect(page.getByText('Why this role',{exact:true})).toHaveCount(0);await expect(page.getByText('Details to know',{exact:true})).toHaveCount(0);await expect(page.getByRole('button',{name:'Archive',exact:true})).toHaveCount(0);
 await page.getByRole('button',{name:'Close',exact:true}).click();
 await page.getByRole('button').filter({hasText:'First role'}).first().click();
 await page.getByText('Review affected roles').click();
 await expect(page.getByText('Second role · Remote',{exact:true})).toBeVisible();
 await page.getByRole('checkbox',{name:/Use this answer/}).check();
 await page.getByPlaceholder(/Write naturally/).fill('No');
 await page.getByRole('button',{name:'Answer and continue'}).click();
 await expect(page.getByPlaceholder(/Write naturally/)).toHaveCount(0,{timeout:12000});
 await page.getByRole('button',{name:'Close',exact:true}).click();
 await page.getByRole('button').filter({hasText:'Writing role'}).first().click();
 const waiting=page.waitForRequest(r=>r.url().endsWith('/answer-status'));
 await page.getByPlaceholder(/Write naturally/).fill('I built a website');
 const posted=page.waitForRequest(r=>r.url().endsWith('/answer')&&r.method()==='POST');
 await page.getByRole('button',{name:'Answer and continue'}).click();
 const headers=(await posted).headers();
 await waiting;
 await expect(page.locator('.answer-preparing')).toBeVisible();
 await expect(page.locator('.answer-preparing .spin')).toHaveCount(0);
 const completion=await page.request.post(url+'/api/test/complete-answer',{headers:{'x-career-csrf':headers['x-career-csrf']}});
 expect(completion.ok()).toBe(true);
 await expect(page.locator('.answer-preparing')).toHaveCount(0,{timeout:1500});
 await page.getByRole('button',{name:'Close',exact:true}).click();
 await page.goto(url+'/#settings/answers');
 await page.getByLabel('Search saved answers').fill('move to Austin');
 await expect(page.locator('.answer-item strong').filter({hasText:'relocate outside'})).toBeVisible();
 await page.getByRole('link',{name:'Messages',exact:true}).click();await expect(page.getByRole('heading',{name:'Calls & follow-ups'})).toBeVisible();await expect(page.getByText('Call with Example Recruiter',{exact:true}).first()).toBeVisible();
 await page.getByRole('link',{name:'People',exact:true}).click();
 await page.getByRole('button').filter({hasText:'Ada Example'}).first().click();
 await expect(page.getByRole('link',{name:'ada@example.org',exact:true})).toBeVisible();
 await page.screenshot({path:path.join(directory,'contact.png'),fullPage:true});
 await page.getByRole('link',{name:/^Today/}).click();await page.setViewportSize({width:390,height:844});
 await expect.poll(()=>page.locator('aside').first().evaluate(el=>el.getBoundingClientRect().right)).toBeLessThanOrEqual(0);
 await expect(page.locator('.overview-usage dt')).toHaveCount(3);
 await aligned();await page.screenshot({path:path.join(directory,'today-mobile.png'),fullPage:true});
 expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
 expect(errors).toEqual([]);console.log('Overview, retired controls, call reminders, professional email and mobile layout passed. Artifacts: '+directory);
}catch(e){console.error(output);throw e}finally{await browser?.close();server.kill('SIGTERM')}

import {chromium,expect} from '@playwright/test';
import {spawn,execFileSync} from 'node:child_process';
import {mkdir} from 'node:fs/promises';
import path from 'node:path';
const root=process.cwd(),port=18777,url=`http://127.0.0.1:${port}`,directory=path.join(root,'.test-output',`ui-audit-${Date.now()}`);
await mkdir(directory,{recursive:true});
execFileSync(path.join(root,'.venv/bin/python'),['-c',`
from pathlib import Path
import sys
from app.store import Store,now
from app import networking as n,contact_email
s=Store(Path(sys.argv[1]));s.set('profile',{'name':'Example Candidate'});s.set('preferences',{'paused':True,'provider':'codex_only'})
j,_=s.upsert_job({'company':'Example Co','title':'Software Engineer','status':'matched','description':'Build useful systems.'})
s.update_job(j,fit={'decision':'match','score':85,'networking':{'score':90},'summary':'Useful match','concerns':['Some unknown hours']})
s.set('networking_installed',True);n.ensure(s,j)
s.execute("INSERT INTO source(id,name,kind,locator,enabled) VALUES('one','Alpha Labs','lever','alpha',1),('two','Beta Labs','lever','beta',0)")
s.set('company_board_checks',{'example co':{'state':'found','checked_at':now(),'reason':'Validated public feed'},'unknown co':{'state':'needs_adapter','checked_at':now(),'reason':'No supported public reader'}})
p,_=n.add_person(s,{'name':'Ada Example','company':'Example Co','role':'Hiring manager','url':'https://example.org/ada','sources':[{'url':'https://example.org/ada','quote':'Ada Example leads the team.'}]},j)
s.execute("UPDATE networking_job SET state='held',held_at=? WHERE job_id=?",(now(),j))
contact_email.save(s,p,{'address':'ada@example.org','source_url':'https://example.org/ada','quote':'Ada Example contact'})
s.execute('INSERT INTO outreach_draft VALUES(?,?,?,?)',(p,j,'Hello Ada, I would like to discuss this role.',now()))
s.execute('INSERT INTO message VALUES(?,?,?,?,?,?,?,?,?,?)',('call-message','call-thread','recruiter@example.org','Call with Example Recruiter','A short introductory call.',now(),j,'interview','{}',1))
s.task('interview','Call with Example Recruiter','Discuss role',j,due=now()+86400,details={'message_id':'call-message'})
s.set('fixture_job',j);s.set('fixture_person',p)
s.set('employer_referrals',{'example referral':'Recorded contact referral','saic':'Existing referral'})
s.set('employer_referral_min_scores',{'saic':75})
import json
s.upsert_job({'company':'SAIC','title':'Qualified SAIC role','status':'matched','fit':json.dumps({'decision':'match','score':75})})
s.upsert_job({'company':'SAIC','title':'Below threshold SAIC role','status':'review','fit':json.dumps({'decision':'review','score':74})})
s.upsert_job({'company':'Example Referral','title':'Referral Engineer'})
for status in ('saved','review','rejected','applied'):
 s.upsert_job({'company':'Fixture '+status,'title':'Additional role '+status,'status':status})
`,directory]);
const server=spawn(path.join(root,'.venv/bin/python'),['-c',`
from pathlib import Path
import sys,uvicorn
from app.api import create_app
app=create_app(Path(sys.argv[1]),run_worker=False,bootstrap=False)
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
 for(const name of ['Add job','Add person','Snooze','Archive'])await expect(page.getByRole('button',{name,exact:true})).toHaveCount(0);
 await expect(page.getByText('Call with Example Recruiter',{exact:true})).toHaveCount(0);
 await page.screenshot({path:path.join(directory,'today.png'),fullPage:true});
 const pipeline=await page.locator('.overview-counts a').evaluateAll(nodes=>nodes.map(n=>({status:n.dataset.status,color:getComputedStyle(n).color,background:getComputedStyle(n).backgroundColor})));
 await page.getByRole('link',{name:'View applications →'}).click();
 await expect(page.locator('.status-summary button[data-status]').first()).toBeVisible();
 const applicationGroups=await page.locator('.status-summary button[data-status]').evaluateAll(nodes=>nodes.map(n=>({status:n.dataset.status,color:getComputedStyle(n).color,background:getComputedStyle(n).backgroundColor})));
 expect(pipeline).toEqual(applicationGroups);
 await page.locator('.status-summary button[data-status=networking_saic]').click();
 await expect(page.getByRole('button').filter({hasText:'Qualified SAIC role'}).first()).toContainText('75/100 fit');
 await expect(page.getByRole('button').filter({hasText:'Below threshold SAIC role'})).toHaveCount(0);
 await page.getByRole('button').filter({hasText:'Qualified SAIC role'}).first().click();
 await page.getByRole('button',{name:'Release referral hold',exact:true}).click();
 await page.getByRole('button',{name:'Close',exact:true}).click();
 await expect(page.locator('.status-summary button[data-status=networking_saic]')).toHaveCount(0);
 await page.evaluate(()=>{location.hash='today'});
 await expect(page.getByRole('heading',{name:'Your search at a glance'})).toBeVisible();
 await expect(page.locator('.overview-counts a[data-status=networking_saic]')).toHaveCount(0);
 await page.getByRole('link',{name:'View applications →'}).click();

 await expect(page.getByRole('button').filter({hasText:'Referral Engineer'}).first()).toContainText('Recorded contact referral');
 await page.getByRole('button').filter({hasText:'Referral Engineer'}).first().click();
 await expect(page.getByRole('heading',{name:'Recorded contact referral',exact:true})).toBeVisible();
 await expect(page.getByRole('button',{name:'Find another contact',exact:true})).toHaveCount(0);
 await page.getByRole('button',{name:'Release referral hold',exact:true}).click();
 await expect(page.getByText('You released this referral hold. Normal application checks still apply.')).toBeVisible();
 await page.getByRole('button',{name:'Close',exact:true}).click();await page.getByRole('button').filter({hasText:'Software Engineer'}).first().click();
 await expect(page.getByText('Why this role',{exact:true})).toHaveCount(0);await expect(page.getByText('Details to know',{exact:true})).toHaveCount(0);await expect(page.getByRole('button',{name:'Archive',exact:true})).toHaveCount(0);
 await page.getByRole('button',{name:'Close',exact:true}).click();
 await page.getByRole('link',{name:'Messages',exact:true}).click();await expect(page.getByRole('heading',{name:'Calls & follow-ups'})).toBeVisible();await expect(page.getByText('Call with Example Recruiter',{exact:true}).first()).toBeVisible();
 await page.getByRole('link',{name:'People',exact:true}).click();
 await page.getByRole('button').filter({hasText:'Ada Example'}).first().click();
 await expect(page.getByRole('link',{name:'ada@example.org',exact:true})).toBeVisible();
 await page.screenshot({path:path.join(directory,'contact.png'),fullPage:true});

 await page.evaluate(()=>{location.hash='settings/sources'});
 const counts=page.locator('.source-toolbar h3');
 await expect(counts).toHaveText('2 sources · 1 enabled · 1 disabled');
 await expect(page.locator('.source-list strong')).toHaveCount(2);
 await expect(page.getByText(/Company board checks/i)).toHaveCount(0);
 await page.getByLabel('Search sources',{exact:true}).fill('beta');
 await expect(page.locator('.source-list strong')).toHaveText(['Beta Labs']);
 const toggle=page.locator('.source-list input');
 await expect(toggle).not.toBeChecked();
 await expect(counts).toHaveText('1 match · 0 enabled · 1 disabled');
 await toggle.check();
 await expect(toggle).toBeEnabled();
 await expect(counts).toHaveText('1 match · 1 enabled · 0 disabled');
 await page.getByLabel('Search sources',{exact:true}).fill('');
 await expect(counts).toHaveText('2 sources · 2 enabled · 0 disabled');

 const routes=['today','applications','messages','people','people/history','settings/profile','settings/preferences','settings/resume','settings/connections','settings/review','settings/sources','settings/networking','settings/answers','settings/usage'];
 for(const width of [1440,390]){
  await page.setViewportSize({width,height:width===390?844:1000});
  for(const route of routes){
   await page.evaluate(r=>{location.hash=r},route);
   await page.waitForTimeout(350);
   await expect(page.locator('.loading').filter({hasText:'Opening your desk'})).toHaveCount(0);
   await page.evaluate(()=>window.scrollTo(0,0));
   await page.screenshot({path:path.join(directory,route.replaceAll('/','-')+'-'+width+'.png'),fullPage:true});
   const overflow=await page.evaluate(()=>document.documentElement.scrollWidth-innerWidth);
   expect(overflow,route+' at '+width+'px has horizontal overflow').toBeLessThanOrEqual(1);
   await expect(page.getByRole('alert')).toHaveCount(0);
   await expect(page.getByRole('region',{name:'Research account access'})).toHaveCount(route==='settings/networking'||route==='people'||route==='people/history'?1:0);
  }
 }
 await page.setViewportSize({width:1440,height:1000});
 await page.goto(url+'/#applications/portals');
 await expect(page.getByRole('dialog',{name:'Employer portals'})).toBeVisible();
 await expect(page.getByText('Unknown application group',{exact:true})).toHaveCount(0);
 await page.getByRole('button',{name:'Close',exact:true}).click();
 await page.evaluate(()=>{location.hash='settings/profile'});
 await page.getByLabel('Full name',{exact:true}).fill('Updated Example Candidate');
 await page.getByRole('button',{name:'Save profile',exact:true}).click();
 await expect(page.getByRole('status')).toContainText('Preferences saved');
 await page.reload();await expect(page.getByLabel('Full name',{exact:true})).toHaveValue('Updated Example Candidate');
 await page.evaluate(()=>{location.hash='messages'});
 await page.getByRole('button',{name:'Open message',exact:true}).click();
 await expect(page.getByRole('dialog',{name:'Message',exact:true})).toBeVisible();
 await expect(page.getByRole('heading',{name:'Call with Example Recruiter'})).toBeVisible();
 await page.getByRole('button',{name:'Close',exact:true}).click();
 await page.route('**/api/people?*',route=>route.fulfill({status:503,contentType:'application/json',body:JSON.stringify({detail:'Contact service unavailable'})}));
 await page.evaluate(()=>{location.hash='people'});
 await expect(page.getByRole('alert')).toContainText('Contact service unavailable');
 await page.unroute('**/api/people?*');
 await page.evaluate(()=>{location.hash='today'});
 await page.setViewportSize({width:390,height:844});
 await page.getByRole('button',{name:'Toggle navigation'}).click();
 await page.getByRole('link',{name:'Applications',exact:true}).click();
 await expect(page.getByRole('heading',{name:'Applications',exact:true})).toBeVisible();
 expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
 expect(errors).toEqual([]);console.log('UI audit: all main sections and nine Settings sections at desktop/mobile widths, portal deep link, profile save/reload, message opening, people error state and mobile navigation passed. Artifacts: '+directory);
}catch(e){console.error(output);throw e}finally{await browser?.close();server.kill('SIGTERM')}

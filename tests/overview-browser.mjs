import {fixturePort, waitForDashboard} from './fixture.mjs';
import {chromium,expect} from '@playwright/test';
import {spawn,execFileSync} from 'node:child_process';
import {mkdir} from 'node:fs/promises';
import path from 'node:path';
const audit=process.argv.includes('--audit');
const root=process.cwd(),port=await fixturePort(),url=`http://127.0.0.1:${port}`,directory=path.join(root,'.test-output',`overview-${Date.now()}`);
await mkdir(directory,{recursive:true});
execFileSync(path.join(root,'.venv/bin/python'),['-c',`
from pathlib import Path
import json,sys
from app.store import Store,now
from app import networking as n,contact_email
s=Store(Path(sys.argv[1]));s.set('profile',{'name':'Example Candidate'});s.set('preferences',{'paused':True,'provider':'codex_only','daily_volume_uncapped':True})
j,_=s.upsert_job({'company':'Example Co','title':'Software Engineer','status':'matched','description':'Build useful systems.'})
s.update_job(j,fit={'decision':'match','score':85,'networking':{'score':90},'summary':'Useful match','concerns':['Some unknown hours']})
s.set('networking_installed',True);n.ensure(s,j)
p,_=n.add_person(s,{'name':'Ada Example','company':'Example Co','role':'Hiring manager','url':'https://example.org/ada','sources':[{'url':'https://example.org/ada','quote':'Ada Example leads the team.'}]},j)
s.execute("UPDATE networking_job SET state='held',held_at=? WHERE job_id=?",(now(),j))
contact_email.save(s,p,{'address':'ada@example.org','source_url':'https://example.org/ada','quote':'Ada Example contact'})
s.execute('INSERT INTO outreach_draft VALUES(?,?,?,?)',(p,'conversation-v1:'+j,'Hi Ada, I’m curious about how you build your team. Would you be open to a short conversation about it?',now()))
s.execute('INSERT INTO message VALUES(?,?,?,?,?,?,?,?,?,?)',('call-message','call-thread','recruiter@example.org','Call with Example Recruiter','A short introductory call.',now(),j,'interview','{}',1))
s.task('interview','Call with Example Recruiter','Discuss role',j,due=now()+86400,details={'message_id':'call-message'})
from app.answers import save_clean
save_clean(s,'Explain the deployment process', 'The team checked every change carefully. '*20+'End of answer.')
save_clean(s,'Would you relocate outside approved areas where only remote work is acceptable?','No')
for title in ('First role','Second role'):
 role,_=s.upsert_job({'company':'Sample Company','title':title,'status':'needs_you','location':'Remote'})
 s.task('browser','Answer needed','',role,details={'question':'Have you used a hosted repository?'})
third,_=s.upsert_job({'company':'Sample Company','title':'Writing role','status':'needs_you','location':'Remote'})
s.task('browser','Answer needed','',third,details={'question':'Describe a project.'})
s.set('application_drain',{'enabled':True,'completed_at':1})
s.set('worker_heartbeat',now())
s.set('worker_lanes',[{'kind':'apply','company':'Example Co'},{'kind':'evaluate','company':'Sample Company'},{'kind':'evaluate','company':'Sample Company'}])
s.execute("INSERT INTO source(id,name,kind,locator,enabled) VALUES('one','Alpha Labs','lever','alpha',1),('two','Beta Labs','lever','beta',0)")
s.set('reader_attempt:example',{'board':'https://example.org/careers','company':'Example Co','state':'unavailable','attempts':1,'reason':'No supported role-link structure found'})
s.set('company_board_checks',{'example co':{'state':'found','checked_at':now(),'reason':'Validated public feed'},'unknown co':{'state':'needs_adapter','checked_at':now(),'reason':'No supported public reader'}})
s.set('employer_referrals',{'example referral':'Recorded contact referral','saic':'Existing referral'})
s.set('employer_referral_min_scores',{'saic':75})
from app.saic import BOARD,key
s.set('saic_last_success',now())
for number,title,score,posted in [('90001','Qualified SAIC role',75,'2026-12-14'),('90002','Newer role',85,'2026-12-13'),('90003','Older role',85,'2026-12-12'),('90004','Below threshold SAIC role',74,'2026-12-15')]:
 s.upsert_job({'company':'SAIC','title':title,'status':'review' if score<75 else 'matched','fit':json.dumps({'decision':'match','score':score}),
               'location':'Reston, VA','salary_min':105000,'salary_max':135000,'currency':'USD','salary_period':'year',
               'description':'Minimum Clearance Required: None'+chr(10)+'Clearance Level Must Be Able to Obtain: Secret',
               'posted_at':posted,'url':BOARD+'/job/'+number,'external_key':key(number)})
s.upsert_job({'company':'Example Referral','title':'Referral Engineer'})
for status in ('saved','review','rejected','applied'):
 s.upsert_job({'company':'Fixture '+status,'title':'Additional role '+status,'status':status,'fit':json.dumps({'score':65})})
`,directory]);
const server=spawn(path.join(root,'.venv/bin/python'),['-c',`
from pathlib import Path
import sys,uvicorn
from app.api import create_app
app=create_app(Path(sys.argv[1]),run_worker=False,bootstrap=False)
async def decide(purpose,*args,**kwargs):
 if purpose=='clarification':
  return {'draft':'I built a website.','explanation':'Add the launch date if you remember it.'}
 assert purpose=='answer_cleanup'
 return {'answer':'I built a website.'}
app.state.ai.decide=decide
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
 await waitForDashboard(server,port);
 browser=await chromium.launch({executablePath:'/usr/bin/google-chrome',headless:true});
 const page=await browser.newPage({viewport:{width:1440,height:1000}}),errors=[];page.on('pageerror',e=>errors.push(e.message));
 await page.goto(url);await page.getByLabel('Dashboard password',{exact:true}).fill('overview-test-password');await page.getByLabel('Confirm password',{exact:true}).fill('overview-test-password');await page.getByRole('button',{name:'Create workspace'}).click();
 await checkToday(page);
 await checkReferrals(page);
 await checkAnswers(page);
 await checkCorrespondence(page);
 await checkAccountWarnings(page);
 if(audit)await auditNavigation(page);
 expect(errors).toEqual([]);
 console.log('Dashboard checks passed. Artifacts: '+directory);
}catch(e){console.error(output);throw e}finally{await browser?.close();server.kill('SIGTERM')}

async function checkAccountWarnings(page){
 let state='sign_in_needed',age=0;
 await page.route('**/api/state?*',async route=>{
  const response=await route.fetch();
  const json=await response.json();
  json.networking={...json.networking,browser_mode:'research',connections:[
   {site:'linkedin',state:'connected',last_checked:Date.now()/1000},
   {site:'indeed',state,last_checked:Date.now()/1000-age}
  ]};
  await route.fulfill({status:200,json});
 });
 await page.evaluate(()=>{location.hash='people'});
 await page.reload();
 const warning=page.getByRole('region',{name:'Research account access'});
 await expect(warning).toContainText('Indeed · sign in needed');
 for(const [next,seconds] of [['sign_in_needed',4100],['verification_needed',0],['connected',0]]){
  state=next;age=seconds;
  await page.reload();
  await expect(page.getByLabel('Conversation filter')).toBeVisible();
  await expect(warning).toHaveCount(0);
 }
 await page.unroute('**/api/state?*');
}

async function checkToday(page){
 await expect(page.getByRole('heading',{name:'Your search at a glance'})).toBeVisible();
 await expect(page.getByRole('heading',{name:'Pipeline',exact:true})).toHaveCount(0);
 await expect(page.getByRole('heading',{name:'Today’s usage'})).toBeVisible();
 await expect(page.getByRole('heading',{name:'Running now'})).toBeVisible();
 await expect(page.locator('.run-live')).toHaveText('3 active');
 await expect(page.locator('.running-now li strong')).toHaveText(['Applying','Grading']);
 await expect(page.locator('.run-detail')).toHaveText(['Example Co','Sample Company × 2']);
 await expect(page.locator('.overview-usage dd')).toHaveText(['0 / ∞','0 / ∞','0 / ∞']);
 await expect(page.getByText('What is waiting',{exact:true})).toHaveCount(0);
 await expect(page.locator('.overview-usage dt')).toHaveText(['Grading','Application attempts','Confirmed applications']);
 for(const name of ['Add job','Add person','Snooze','Archive'])await expect(page.getByRole('button',{name,exact:true})).toHaveCount(0);
 await expect(page.getByText('Call with Example Recruiter',{exact:true})).toHaveCount(0);
 for(const width of [390,1440]){
  await page.setViewportSize({width,height:width===390?844:1000});
  if(width===390)await expect.poll(()=>page.locator('aside').first().evaluate(el=>el.getBoundingClientRect().right)).toBeLessThanOrEqual(0);
  await expect(page.locator('.overview-usage dt')).toHaveCount(3);
  const left=await page.locator('.run-icon').evaluateAll(items=>items.map(el=>el.getBoundingClientRect().left));
  expect(new Set(left).size).toBe(1);
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
  await page.screenshot({path:path.join(directory,width===390?'today-mobile.png':'today.png'),fullPage:true});
 }
}

async function checkSaicReview(page){
 const category=page.locator('.status-summary button[data-status=saic_review]');
 const rows=page.locator('.job-row[data-status=saic_review]');
 const dialog=page.getByRole('dialog');
 await expect(category).toContainText('SAIC Review');
 await expect(category.locator('strong')).toHaveText('3');
 await category.click();
 await expect(page.locator('.saic-scan')).toHaveText(/Last successful scan .* E[SD]T/);
 await expect(rows.locator('.role-identity strong')).toHaveText(['Newer role','Older role','Qualified SAIC role']);
 await expect(page.getByText('Below threshold SAIC role')).toHaveCount(0);
 await expect(rows.last()).toContainText('75/100 fit');
 await expect(rows.last()).toContainText('Secret');
 for(const width of [390,1440]){
  await page.setViewportSize({width,height:width===390?844:1000});
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
  await page.screenshot({animations:'disabled',path:path.join(directory,'saic-list-'+width+'.png'),fullPage:true});
  await rows.last().click();
  const header=dialog.locator('.job-heading');
  await expect(header).toContainText('Posted Dec 14, 2026');
  await expect(header).toContainText('Reston, VA');
  await expect(header).toContainText('105,000');
  await expect(header).toContainText('Secret');
  await expect(header.getByRole('link',{name:'Open role'})).toHaveAttribute('href','https://eihu.fa.us8.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX/job/90001');
  await expect(header.getByRole('button')).toHaveText(['Skip','I applied']);
  await expect(dialog.getByRole('button',{name:'Release referral hold'})).toHaveCount(0);
  expect(await dialog.evaluate(el=>el.scrollWidth<=el.clientWidth)).toBe(true);
  await page.screenshot({animations:'disabled',path:path.join(directory,'saic-detail-'+width+'.png')});
  await dialog.getByRole('button',{name:'Close',exact:true}).click();
 }
 for(const remaining of [2,1,0]){
  await rows.first().click();
  await dialog.getByRole('button',{name:remaining?'Skip':'I applied',exact:true}).click();
  await expect(dialog.locator(remaining?'.badge.skipped':'.receipt-status')).toBeVisible();
  await expect(dialog.locator('.badge.saic_review')).toHaveCount(0);
  await dialog.getByRole('button',{name:'Close',exact:true}).click();
  await expect(rows).toHaveCount(remaining);
 }
 await expect(category).toHaveCount(0);
 await expect(page.locator('.job-row[data-status=unconfirmed]')).toContainText('Qualified SAIC role');
}

async function checkReferrals(page){
 const applications=page.getByRole('navigation').getByRole('link',{name:'Applications',exact:true});
 await applications.click();
 await expect(page.locator('.status-stage-label')).toHaveText(['Pipeline','Blocked','Outcomes']);
 const applicationGroups=await page.locator('.status-summary button[data-status]').evaluateAll(nodes=>nodes.map(n=>({status:n.dataset.status,background:getComputedStyle(n).backgroundColor})));
 expect(applicationGroups.map(g=>g.status)).toEqual(['unscored','review','networking_hold','saic_review','needs_input','applied','rejected','skipped','interviews']);
 expect(new Set(applicationGroups.map(g=>g.background)).size).toBeGreaterThanOrEqual(3);
 await checkSaicReview(page);
 await page.getByRole('link',{name:'Today',exact:true}).click();
 await applications.click();
 await expect(page.getByRole('button').filter({hasText:'Referral Engineer'}).first()).toContainText('Recorded contact referral');
 await page.getByRole('button').filter({hasText:'Referral Engineer'}).first().click();
 await expect(page.getByRole('heading',{name:'Recorded contact referral',exact:true})).toBeVisible();
 await expect(page.getByRole('button',{name:'Find another contact',exact:true})).toHaveCount(0);
 await page.getByRole('button',{name:'Release referral hold',exact:true}).click();
 await expect(page.getByText('You released this referral hold. Normal application checks still apply.')).toBeVisible();
 await page.getByRole('button',{name:'Close',exact:true}).click();
}

async function checkQuestionDraft(page){
 const button=name=>page.getByRole('button',{name,exact:true});
 const editor=page.getByPlaceholder(/Write naturally/);
 const requests=[];
 const track=r=>{if(r.url().endsWith('/answer'))requests.push(r.url())};
 page.on('request',track);
 await button('Ask a question').click();
 const request=page.waitForRequest(r=>r.url().endsWith('/clarify'));
 await button('Draft answer').click();
 expect((await request).postDataJSON()).toEqual({question:'Describe a project.',message:'',draft:true});
 const draft=page.locator('.question-draft');
 await expect(draft).toContainText('I built a website.');
 await expect(draft.locator('.draft-note')).toContainText('Add the launch date');
 for(const width of [390,1440]){
  await page.setViewportSize({width,height:width===390?844:1000});
  await draft.scrollIntoViewIfNeeded();
  await expect(button('Use draft')).toBeInViewport({ratio:1});
  expect(await draft.evaluate(el=>el.closest('dialog').scrollWidth-el.closest('dialog').clientWidth)).toBeLessThanOrEqual(1);
  await page.screenshot({path:path.join(directory,'draft-'+width+'.png'),animations:'disabled'});
 }
 page.once('dialog',dialog=>dialog.dismiss());
 await button('Use draft').click();
 await button('Answer').click();
 await expect(editor).toHaveValue('Still editable');
 await button('Ask a question').click();
 page.once('dialog',dialog=>dialog.accept());
 await button('Use draft').click();
 await expect(editor).toHaveValue('I built a website.');
 await expect(editor).toBeEditable();
 await button('Ask a question').click();
 await page.getByLabel('Ask about this question').fill('Can you write a shorter version?');
 const followUp=page.waitForRequest(r=>r.url().endsWith('/clarify'));
 await button('Ask').click();
 expect((await followUp).postDataJSON()).toEqual({question:'Describe a project.',message:'Can you write a shorter version?'});
 await expect(draft).toHaveCount(2);
 expect(requests).toEqual([]);
 page.off('request',track);
}

async function checkAnswers(page){
 await page.getByRole('button').filter({hasText:'Software Engineer'}).first().click();
 await expect(page.getByText('Why this role',{exact:true})).toHaveCount(0);await expect(page.getByText('Details to know',{exact:true})).toHaveCount(0);await expect(page.getByRole('button',{name:'Archive',exact:true})).toHaveCount(0);
 await page.getByRole('button',{name:'Close',exact:true}).click();
 const first=page.getByRole('button').filter({hasText:'First role'}).first();
 await first.click();
 const delayed=Promise.withResolvers();
 await page.route('**/api/tasks/*/answer',route=>delayed.resolve(route),{times:1});
 await page.getByPlaceholder(/Write naturally/).fill('No');
 await page.getByRole('button',{name:'Answer and continue'}).click();
 const pending=await delayed.promise;
 await page.keyboard.press('Escape');
 await page.getByRole('button').filter({hasText:'Writing role'}).first().click();
 await expect(page.getByPlaceholder(/Write naturally/)).toBeEnabled();
 await pending.fulfill({status:503,json:{detail:'Previous role failed'}});
 await (await pending.request().response()).finished();
 await page.getByPlaceholder(/Write naturally/).fill('Still editable');
 await expect(page.getByText('Previous role failed')).toHaveCount(0);
 await checkQuestionDraft(page);
 await page.keyboard.press('Escape');
 await first.click();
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
 const acknowledged=page.waitForResponse(r=>r.url().endsWith('/answer')&&r.request().method()==='POST');
 const start=Date.now();
 const posted=page.waitForRequest(r=>r.url().endsWith('/answer')&&r.method()==='POST');
 await page.getByRole('button',{name:'Preview answer'}).click();
 const headers=(await posted).headers();
 await acknowledged;expect(Date.now()-start).toBeLessThan(1500);
 await waiting;
 await expect(page.locator('.answer-preparing')).toBeVisible();
 await expect(page.locator('.answer-preparing .spin')).toHaveCount(0);
 const completion=await page.request.post(url+'/api/test/complete-answer',{headers:{'x-career-csrf':headers['x-career-csrf']}});
 expect(completion.ok()).toBe(true);
 await expect(page.locator('.answer-preparing')).toHaveCount(0,{timeout:1500});
 const editor=page.getByLabel('Review your answer',{exact:true});
 await expect(editor).toHaveValue('I built a website.');
 expect(await editor.evaluate(el=>getComputedStyle(el.closest('.task')).backgroundImage)).toBe('none');
 await page.getByRole('button',{name:'Use original'}).click();
 await expect(editor).toHaveValue('I built a website');
 await page.getByRole('button',{name:'Use rewrite'}).click();
 await page.getByRole('button',{name:'Close',exact:true}).click();
 await page.getByRole('button').filter({hasText:'Writing role'}).first().click();
 await expect(editor).toHaveValue('I built a website.');
 for(const width of [390,1440]){
  await page.setViewportSize({width,height:width===390?844:1000});
  const card=page.locator('.task.application-question');
  await expect(card).toHaveCSS('background-color','rgb(255, 243, 217)');
  await expect(card).toHaveCSS('border-right-color','rgb(222, 194, 139)');
  await expect(card).toHaveCSS('border-right-width','1px');
  await expect(editor).toHaveCSS('background-color','rgb(255, 255, 255)');
  await expect.poll(async()=>{
   const box=await card.boundingBox(),drawer=await page.getByRole('dialog').boundingBox();
   return drawer.x+drawer.width-box.x-box.width;
  }).toBeGreaterThanOrEqual(12);
  await page.screenshot({path:path.join(directory,'answer-preview-'+width+'.png'),animations:'disabled'});
  expect(await editor.evaluate(el=>el.clientWidth/el.closest('.task').clientWidth)).toBeGreaterThan(.65);
  expect(await editor.evaluate(el=>el.closest('dialog').scrollWidth-el.closest('dialog').clientWidth)).toBeLessThanOrEqual(1);
 }
 await page.setViewportSize({width:390,height:560});
 const edited='I built the website myself.';
 await editor.fill(edited);
 const drawer=page.getByRole('dialog'),approve=drawer.getByRole('button',{name:'Approve and continue'});
 await drawer.evaluate(el=>el.scrollTop=el.scrollHeight);
 expect(await drawer.evaluate(el=>el.scrollTop)).toBeGreaterThan(100);
 await page.route('**/api/tasks/*/answer',route=>route.fulfill({status:503,json:{detail:'Answer service busy'}}),{times:1});
 await approve.click();
 const alert=drawer.getByRole('alert');
 await expect(alert).toContainText('Answer service busy');
 await page.screenshot({path:path.join(directory,'answer-error.png'),animations:'disabled'});
 await expect(alert).toBeInViewport({ratio:1});
 await expect(editor).toHaveValue(edited);
 await expect(approve).toBeEnabled();
 // Dragging from the editor to the backdrop and clicking the dialog border both stay inside the workflow.
 const box=await editor.boundingBox();
 await page.mouse.move(box.x+15,box.y+box.height-12);
 await page.mouse.down();
 await page.mouse.move(2,box.y+box.height-12,{steps:4});
 await page.mouse.up();
 await expect(editor).toHaveValue(edited);
 const frame=await drawer.boundingBox();
 await page.mouse.click(frame.x,frame.y+frame.height-35);
 await expect(editor).toHaveValue(edited);
 const release=Promise.withResolvers();
 let approvals=0;
 await page.route('**/api/tasks/*/answer',async route=>{
  approvals++;
  await release.promise;
  await route.continue();
 });
 await approve.click();
 await expect(drawer.getByRole('button',{name:'Working…'})).toBeDisabled();
 await expect(alert).toHaveCount(0);
 await drawer.locator('form.answer-form').evaluate(form=>form.requestSubmit());
 release.resolve();
 await expect(editor).toHaveCount(0);
 expect(approvals).toBe(1);
 await expect(drawer.getByRole('status')).toContainText('Answer saved');
 await page.mouse.click(2,300);
 await expect(drawer).toHaveCount(0);
 await page.getByRole('button').filter({hasText:'Software Engineer'}).first().click();
 await expect(page.getByRole('dialog',{name:'Example Co'})).toBeVisible();
 await expect(page.getByText(/Answer service busy|Answer saved/)).toHaveCount(0);
 await page.keyboard.press('Escape');
 await expect(drawer).toHaveCount(0);
 await page.setViewportSize({width:1440,height:1000});
 await page.goto(url+'/#settings/answers');
 await expect(page.locator('.saved-preview').filter({hasText:'Describe a project.'}).locator('p')).toHaveText(edited);
 const preview=page.locator('.saved-preview').filter({hasText:'Explain the deployment process'});
 await expect(preview).toBeVisible();
 expect(await preview.locator('.setting-text p').evaluate(p=>p.scrollWidth>p.clientWidth&&getComputedStyle(p).textOverflow==='ellipsis')).toBe(true);
 await preview.getByRole('button',{name:'Edit'}).click();
 const dialog=page.getByRole('dialog',{name:'Edit answer'});
 await expect(dialog.getByLabel('Your answer')).toHaveValue(/End of answer\.$/);
 await dialog.getByRole('button',{name:'Close',exact:true}).click();
 await page.getByLabel('Search saved answers').fill('move to Austin');
 await expect(page.locator('.answer-item strong').filter({hasText:'relocate outside'})).toBeVisible();
}

async function checkCorrespondence(page){
 await expect(page.getByRole('link',{name:'Messages',exact:true})).toHaveCount(0);
 await page.evaluate(()=>{location.hash='messages'});
 await expect(page.getByRole('heading',{name:'Applications',exact:true})).toBeVisible();
 await page.getByRole('button').filter({hasText:'Software Engineer'}).first().click();
 const role=page.getByRole('dialog',{name:'Example Co'});
 await role.getByRole('button',{name:'Close',exact:true}).click();
 await page.route('**/api/jobs/*',route=>route.fulfill({status:503,json:{detail:'Busy, try again'}}),{times:1});
 await page.getByRole('button').filter({hasText:'Software Engineer'}).first().click();
 await expect(page.getByRole('dialog').getByRole('alert')).toContainText('Busy, try again');
 await page.getByRole('button',{name:'Retry',exact:true}).click();
 await expect(role).toBeVisible();
 await expect(role.getByRole('button',{name:'Activity'})).toHaveCount(0);
 await role.getByRole('button',{name:'Messages',exact:true}).click();
 await role.getByRole('button',{name:/Call with Example Recruiter/}).click();
 const message=page.getByRole('dialog',{name:'Message',exact:true});
 await expect(message.getByText('A short introductory call.')).toBeVisible();
 await expect(message.getByRole('button',{name:'Draft reply'})).toHaveCount(0);
 await message.getByRole('button',{name:'Close',exact:true}).click();
 await role.getByRole('button',{name:'Close',exact:true}).click();
 await page.getByRole('link',{name:'People',exact:true}).click();
 await page.getByRole('tab',{name:'Job contacts',exact:true}).click();
 await page.getByRole('button').filter({hasText:'Ada Example'}).first().click();
 await expect(page.getByRole('link',{name:'ada@example.org',exact:true})).toBeVisible();
 await page.screenshot({path:path.join(directory,'contact.png'),fullPage:true});
}

async function auditNavigation(page){
 await page.setViewportSize({width:1440,height:1000});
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

 const routes=['today','applications','people','people/history','settings/profile','settings/preferences','settings/resume','settings/connections','settings/sources','settings/networking','settings/answers','settings/usage'];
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
   await expect(page.getByRole('region',{name:'Research account access'})).toHaveCount(route==='settings/networking'||route==='settings/connections'||route==='people'||route==='people/history'?1:0);
   if(route==='settings/usage'){
    await page.getByText('Full private backup',{exact:true}).click();
    const download=page.getByRole('button',{name:'Download full backup'});
    await expect(download).toBeDisabled();
    const consent=page.getByRole('checkbox',{name:/Full backups include/});
    await consent.check();
    await expect(download).toBeEnabled();
    await consent.uncheck();
    await expect(download).toBeDisabled();
   }
   if(route==='settings/profile'){
    await expect(page.getByText('Candidate background',{exact:true})).toHaveCount(0);
    await expect(page.getByLabel('United States citizen',{exact:true})).toHaveValue('');
    const permissions=page.locator('details').filter({hasText:'Application permissions'});
    await expect(permissions.getByRole('switch')).toHaveCount(3);
    await expect(permissions).toContainText('Allow submission of approved roles');
   }
   if(route==='settings/sources'||route==='settings/answers'){
    if(route==='settings/sources'){
     await expect(page.getByText('Early company leads',{exact:false})).toHaveCount(0);
     await expect(page.getByText('Job board reader tests',{exact:false})).toHaveCount(0);
     await expect(page.getByRole('switch',{name:'Hiring discussions'})).toBeVisible();
     await page.getByRole('button',{name:'Add source'}).click();
    }else await page.locator('.saved-preview').first().getByRole('button',{name:'Edit'}).click();
    const modal=page.getByRole('dialog');
    await expect(modal.locator('.form-actions .primary')).toBeVisible();
    const sizes=await modal.evaluate(el=>{
     const box=el.getBoundingClientRect(),field=el.querySelector('.field').getBoundingClientRect();
     return [field.left-box.left,box.right-field.right,el.querySelector('.form-actions .primary').offsetWidth/box.width,el.scrollWidth-el.clientWidth];
    });
    expect(Math.min(sizes[0],sizes[1])).toBeGreaterThan(12);
    expect(sizes[2]).toBeLessThan(.55);
    expect(sizes[3]).toBeLessThanOrEqual(1);
    await page.screenshot({animations:'disabled',path:path.join(directory,'dialog-'+route.split('/')[1]+'-'+width+'.png')});
    await modal.getByRole('button',{name:'Cancel'}).click();
    await expect(modal).toHaveCount(0);
   }
  }
 }
 await page.setViewportSize({width:1440,height:1000});
 await page.goto(url+'/#applications/portals');
 await expect(page.getByRole('dialog',{name:'Employer portals'})).toBeVisible();
 await expect(page.getByText('Unknown application group',{exact:true})).toHaveCount(0);
 await page.getByRole('button',{name:'Close',exact:true}).click();
 await page.getByRole('link',{name:'Settings',exact:true}).click();
 await page.getByLabel('Full name',{exact:true}).fill('Updated Example Candidate');
 await page.getByRole('button',{name:'Save profile',exact:true}).click();
 await expect(page.getByRole('status')).toContainText('Preferences saved');
 await page.reload();await expect(page.getByLabel('Full name',{exact:true})).toHaveValue('Updated Example Candidate');
 await page.route('**/api/people?*',route=>route.fulfill({status:503,contentType:'application/json',body:JSON.stringify({detail:'Contact service unavailable'})}));
 await page.evaluate(()=>{location.hash='people/jobs'});
 await expect(page.getByRole('alert')).toContainText('Contact service unavailable');
 await page.unroute('**/api/people?*');
 await page.evaluate(()=>{location.hash='today'});
 await page.setViewportSize({width:390,height:844});
 await page.getByRole('button',{name:'Toggle navigation'}).click();
 await page.getByRole('link',{name:'Applications',exact:true}).click();
 await expect(page.getByRole('heading',{name:'Applications',exact:true})).toBeVisible();
 expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
 await page.getByRole('button',{name:'Toggle navigation'}).click();
 await page.getByRole('link',{name:'Settings',exact:true}).click();
 await expect(page.getByLabel('Full name',{exact:true})).toBeVisible();
 await page.getByRole('button',{name:'Toggle navigation'}).click();
 await page.getByRole('button',{name:'Sign out'}).click();
 await expect(page.getByLabel('Dashboard password',{exact:true})).toBeVisible();
}

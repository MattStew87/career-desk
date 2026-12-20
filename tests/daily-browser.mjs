import {fixturePort, waitForDashboard} from './fixture.mjs';
// Real dashboard, API, scheduler and queues. All external work stays in this fixture.
import {chromium,expect} from '@playwright/test';
import {spawn} from 'node:child_process';
import {mkdir} from 'node:fs/promises';
import path from 'node:path';
const root=process.cwd(),port=await fixturePort(),url=`http://127.0.0.1:${port}`,directory=path.join(root,'.test-output',`daily-${Date.now()}`);
await mkdir(directory,{recursive:true});
const server=spawn(path.join(root,'.venv/bin/python'),['-c',`
from pathlib import Path
import sys,uvicorn,asyncio
from app import api, discovery, worker, company_boards
from app.sessions import schema, engine
from app.store import now
app=api.create_app(Path(sys.argv[1]),bootstrap=False)
s=app.state.store
s.set('preferences',{'paused':True,'daily_volume_uncapped':True,'hn_enabled':False,'telegram_enabled':False})
s.set('profile',{'name':'Example Candidate','salary_default':115000,'country':'United States','auto_submit':True,'apply_with_missing_terms':True})
s.set('source_expansion_at',now())
from app.answers import save_clean
save_clean(s,'Have you ever worked for or been employed by any company other than Sample Co?','No')
s.execute("INSERT INTO source(id,kind,name,locator) VALUES('x','ashby','Example','x')")
schema.activate(s)
api.readiness=worker.readiness=engine.readiness=lambda _: []
app.state.worker.ai_ready=lambda:True
company_boards.schedule=lambda _:None
async def board(source):
    return [dict(title='Data Engineer',company='Example '+str(i),description='Build production data pipelines.',source='ashby:x',
           url='https://example.org/jobs/'+str(i),external_key=str(i),location='Remote US') for i in range(5)]
discovery.fetch_source=board
sys.path.insert(0,'tests')
from test_workflow import fit_result
async def score(purpose,prompt,context,schema,jid):
    if purpose=='networking_score':return {'interest':10,'experience':10,'essential_gap':False,'reason':'No referral fit'}
    assert purpose=='match'
    return fit_result(salary_max=110000,score=95-int(context['job']['company'].split()[-1]),role_track='data',core_duty_quote='Build production data pipelines.')
app.state.ai.decide=score
active=set()
async def apply(jid):
    assert s.job(jid)['company']!='Example 0'
    active.add(jid)
    await asyncio.sleep(1.7)
    if len(active)>1:s.event('parallel','Overlapping application workers')
    active.remove(jid)
    s.update_job(jid,status='needs_you',answers={'Experience':{'value':'Sample answer'},'Location':{'value':'Boston'},'Start date':{'value':'Flexible'}})
    s.set('last_screen:'+jid,{'path':'evidence/sample.png','at':now()})
    if s.job(jid)['company']=='Example 4':
        if not s.get('question_resolution:'+jid):
            s.task('browser','Question','Answer needed',jid,details={'question':'Can you attend a weekly demo?'})
            return
        s.event('fixture_resumed','Answered role ran again',jid)
    s.task('browser','Agent needs attention','Unable to continue',jid,details={'question':''})
app.state.browser.run=apply
@app.post('/fixture/issue')
def issue():
    jid,_=s.upsert_job(dict(company='Example receipt',title='Engineer',status='needs_you'))
    s.task('browser','Application was not sent','A previous attempt failed.',jid,details={'question':''})
    return jid

@app.post('/fixture/receipt/{jid}')
def receipt(jid:str):
    s.update_job(jid,status='applied',submission_state='confirmed',applied_at=now())
    s.event('email_receipt','Fixture receipt',jid)
for _ in range(2):
    app.router.routes.insert(0,app.router.routes.pop())  # Before the static mount.
uvicorn.run(app,host='127.0.0.1',port=int(sys.argv[2]))
`,directory,String(port)],{cwd:root,stdio:['ignore','pipe','pipe']});
let output='',browser;
server.stderr.on('data',b=>output=(output+b).slice(-3000));
try{
 await waitForDashboard(server,port);
 browser=await chromium.launch({executablePath:'/usr/bin/google-chrome',headless:true});
 const page=await browser.newPage({viewport:{width:1440,height:1000}}),errors=[];
 page.on('pageerror',e=>errors.push(e.message));
 page.on('response',r=>{if(r.status()>=400)errors.push(r.url()+' '+r.status())});
 const button=name=>page.getByRole('button',{name,exact:true});
 const card=page.getByRole('region',{name:'Daily session'});
 async function check(name){
   for(const width of [1440,390]){
     await page.setViewportSize({width,height:930});
     await expect(card).toBeVisible();
     await expect(page.getByRole('heading',{name:'Pipeline',exact:true})).toHaveCount(0);
     await expect(page.getByRole('heading',{name:'Running now'})).toBeVisible();
     await expect(page.getByRole('heading',{name:'Today’s usage'})).toBeVisible();
     await page.waitForFunction(()=>!document.getAnimations().some(a=>a.playState==='running'&&a.effect?.getTiming().iterations!==Infinity));
     expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
     await page.screenshot({path:path.join(directory,name+'-'+width+'.png')});
   }
 }
 await page.goto(url);
 for(const label of ['Dashboard password','Confirm password'])await page.getByLabel(label,{exact:true}).fill('daily-test-password');
 await button('Create workspace').click();
 await check('idle');
 // Expire both reads, then verify that a successful refresh clears only that warning.
 await page.evaluate(()=>{
   const normal=AbortSignal.timeout;
   let remaining=2;
   AbortSignal.timeout=function(ms){
     if(ms===10000&&remaining>0){
       if(!--remaining)AbortSignal.timeout=normal;
       return AbortSignal.abort(new DOMException('Simulated delay','TimeoutError'));
     }
     return normal.call(this,ms);
   };
   document.dispatchEvent(new Event('visibilitychange'));
 });
 const delayed=page.getByText(/Dashboard refresh delayed/);
 await expect(delayed).toBeVisible();
 await delayed.getByRole('button',{name:'Retry'}).click();
 await expect(delayed).toHaveCount(0);
 await page.screenshot({path:path.join(directory,'evidence','sample.png'),clip:{x:0,y:0,width:12,height:8}});
 await button('Start session').click();
 await button('Pause').click();
 await button('Resume').click();
 await expect(card.locator('input')).toHaveCount(5,{timeout:30000});
 await card.locator('input').first().uncheck();
 await expect(card.getByText('4 of 5 selected')).toBeVisible();
 const match=card.locator('.daily-match').first();
 await expect(match.locator('summary')).toContainText('Up to $110,000 / year');
 await match.locator('summary').click();
 await expect(match.getByRole('link',{name:'View posting'})).toHaveAttribute('href','https://example.org/jobs/0');
 await match.locator('summary').click();
 await expect(card).toContainText('5 board listings checked');
 await check('shortlist');
 await button('Approve 4 & skip 1').click();
 await expect(card).toHaveAttribute('data-phase','finished',{timeout:35000});
 await expect(button('Next 40')).toBeDisabled();
 await expect(card).toContainText('Batch in progress');
 await expect(card.locator('.overline')).toContainText('Current batch');
 await expect(card.locator('.daily-counts')).toHaveCount(0);
 const rows=card.locator('.batch-row');
 await expect(card).toContainText('4 need your attention');
 await expect(rows).toHaveCount(2);
 await expect(rows.first()).toContainText('Review form');
 await check('finished');
 const state=await page.evaluate(()=>fetch('/api/state?scope=today').then(r=>r.json()));
 expect(state.activity.some(e=>e.kind==='parallel')).toBe(true);
 expect(state.batch.items.length).toBe(5);
 expect(state.batch.items.find(i=>i.company==='Example 0')).toMatchObject({stage:'skipped',blocks_next:false});
 await button('All 5 roles').press('Enter');
 await expect(rows).toHaveCount(4);
 await expect(rows.locator('.batch-tag')).toHaveText(['Agent issue','Agent issue','Agent issue','Needs answer']);
 await check('batch-roles');
 await button('Back to recap').press('Enter');
 await expect(rows).toHaveCount(2);
 await rows.first().click();
 await expect(page.getByRole('link',{name:'Last screenshot'})).toHaveAttribute('href','/api/evidence/sample.png');
 const screenshot=page.waitForEvent('popup');
 await page.getByRole('link',{name:'Last screenshot'}).click();
 const image=await screenshot;
 await expect(image.locator('img')).toHaveJSProperty('naturalWidth',12);
 await image.close();
 await expect(button('Activity')).toHaveCount(0);
 await expect(page.getByText('Application progress')).toHaveCount(0);
 const question=page.getByLabel('Application question');
 const used=page.getByLabel('Answer for this application');
 const recorded=page.locator('details.recorded');
 const disclosure=recorded.locator('summary');
 const count=disclosure.locator('span');
 const writes=[];
 page.on('request',r=>{if(r.url().endsWith('/record-answer'))writes.push(r.postDataJSON())});
 await expect(page.getByRole('link',{name:'Open form'})).toHaveAttribute('href',/example.org\/jobs\/[1-4]/);
 await expect(page.locator('.manual-steps + .attempt-line + .form-help')).toBeVisible();
 await expect(disclosure).toContainText('Recorded answers');
 await expect(recorded.getByText('Sample answer')).toBeHidden();
 await disclosure.focus();
 await page.keyboard.press('Enter');
 await expect(recorded.getByText('Sample answer')).toBeVisible();
 await disclosure.click();
 await expect(page.locator('.attempt-line')).toContainText('1 agent attempt');
 await expect(button('Get a draft')).toHaveAttribute('aria-pressed','true');
 await question.fill('Have you ever worked for us?*\nOptions\nHave you ever worked for us?*\nYES\nNO');
 await button('Draft answer').click();
 await expect(page.locator('.answer-draft p')).toHaveText('NO');
 await button('Clear').click();
 await question.fill('Desired annual base salary? Numbers only');
 await button('Draft answer').click();
 await expect(page.getByRole('status').filter({hasText:'110000'})).toBeVisible();
 await button('Clear').click();
 await question.fill('Have you ever worked for us?');
 await button('Draft answer').click();
 await expect(page.locator('.answer-draft p')).toHaveText('No');
 await button('Use this draft').click();
 await expect(used).toHaveValue('No');
 await used.fill('No, never.');
 await button('Get a draft').click();
 await expect(page.locator('.answer-draft p')).toHaveText('No');
 await button('Record answer').click();
 await expect(used).toHaveValue('No, never.');
 expect(writes).toHaveLength(0);
 await expect(count).toHaveText('3');
 await button('Save answer').click();
 await expect(count).toHaveText('4');
 await expect(recorded.getByText('No, never.')).toBeHidden();
 expect(writes).toEqual([{question:'Have you ever worked for us?',answer:'No, never.'}]);
 await question.fill('Which team?');
 await used.fill('Backend');
 await button('Save answer').click();
 await expect(count).toHaveText('5');
 await disclosure.press('Enter');
 const search=page.getByLabel('Search recorded answers');
 await search.fill('Backend');
 await expect(recorded.locator('.form-answer')).toHaveCount(1);
 await recorded.locator('.form-answer').filter({hasText:'Which team?'}).getByRole('button',{name:'Edit'}).click();
 await expect(used).toHaveValue('Backend');
 await expect(used).toBeFocused();
 await expect(search).toBeHidden();
 await used.fill('Platform');
 await button('Update answer').click();
 await expect(recorded).toContainText('Platform');
 expect(writes.at(-1)).toEqual({question:'Which team?',answer:'Platform',previous:'Backend'});
 async function capture(name){
   for(const width of [1440,390]){
     await page.setViewportSize({width,height:930});
     if(name==='recorded'){
       await recorded.evaluate(el=>el.scrollIntoView({block:'center'}));
       await expect(recorded).toHaveCSS('border-right-width','1px');
       await expect(recorded).toHaveCSS('margin-top','18px');
       expect(await recorded.evaluate(el=>getComputedStyle(el).backgroundColor!==getComputedStyle(el.parentElement).backgroundColor)).toBe(true);
     }else await page.locator('dialog').evaluate(d=>{d.scrollTop=0});
     expect(await page.locator('dialog').evaluate(d=>d.scrollWidth-d.clientWidth)).toBeLessThanOrEqual(1);
     await page.screenshot({path:path.join(directory,name+'-'+width+'.png')});
   }
 }
 await button('Get a draft').click();
 await question.fill('Have you ever worked for us?');
 await button('Draft answer').click();
 await expect(page.locator('.answer-draft p')).toHaveText('No, never.');
 await button('Clear').click();
 await capture('manual');
 const proof=page.getByRole('link',{name:'Your screenshot',exact:true});
 const verified=page.getByRole('checkbox',{name:/screenshot confirms/i});
 const savePhoto=button('Save screenshot');
 const sample=path.join(directory,'evidence','sample.png');
 async function choosePhoto(label,file=sample){
   const picker=page.waitForEvent('filechooser');
   await button(label).click();
   await (await picker).setFiles(file);
   await expect(savePhoto).toBeVisible();
 }
 await choosePhoto('Add screenshot');
 await expect(proof).toHaveCount(0);
 const fullPreview=page.waitForEvent('popup');
 await page.getByRole('link',{name:'View full screenshot'}).click();
 const preview=await fullPreview;
 await expect(preview.locator('img')).toHaveJSProperty('naturalWidth',12);
 await preview.close();
 await button('Cancel').click();
 await expect(savePhoto).toHaveCount(0);
 await choosePhoto('Add screenshot');
 await page.route('**/api/jobs/*/screenshot',route=>route.abort(),{times:1});
 await savePhoto.click();
 await expect(page.getByRole('alert').first()).toBeVisible();
 await expect(proof).toHaveCount(0);
 await savePhoto.click();
 await expect(proof).toBeVisible();
 const originalProof=await proof.getAttribute('href');
 await expect(verified).not.toBeChecked();
 await verified.check();
 const replacementFile=path.join(directory,'shortlist-1440.png');
 await choosePhoto('Replace screenshot',replacementFile);
 await savePhoto.click();
 await expect(proof).not.toHaveAttribute('href',originalProof);
 await expect(page.getByRole('img',{name:'Saved screenshot'})).toHaveJSProperty('naturalWidth',1440);
 await expect(verified).not.toBeChecked();
 const replacement=await proof.getAttribute('href');
 expect((await page.request.get(url+originalProof)).ok()).toBe(true);
 await expect(page.getByRole('link',{name:'Agent screenshot'})).toHaveAttribute('href','/api/evidence/sample.png');
 await expect(page.locator('dialog .badge').first()).toHaveText('Agent issue');
 await capture('manual-evidence');
 await page.keyboard.press('Escape');
 await rows.first().click();
 await expect(proof).toHaveAttribute('href',replacement);
 await expect(verified).not.toBeChecked();
 await disclosure.click();
 await expect(search).toHaveValue('');
 await expect(recorded.getByText('Platform',{exact:true})).toBeVisible();
 await capture('recorded');
 await disclosure.click();
 const showApplying=async route=>{
   const response=await route.fetch();
   const data=await response.json();
   await route.fulfill({response,json:{...data,status:'applying',workflow_group:'applying',submission_state:'pending'}});
 };
 await page.route('**/api/jobs/*',showApplying);
 await button('I submitted this myself').click();
 await expect(page.getByRole('dialog').locator('.badge.applying')).toBeVisible();
 await expect(page.locator('.receipt-status')).toHaveCount(0);
 await expect(button('Check now')).toHaveCount(0);
 await expect(page.getByText('Record outcome',{exact:true})).toHaveCount(0);
 await page.unroute('**/api/jobs/*',showApplying);
 await page.evaluate(()=>document.dispatchEvent(new Event('visibilitychange')));
 await expect(page.getByText('Awaiting confirmation',{exact:true})).toBeVisible();
 await expect(proof).toHaveAttribute('href',replacement);
 await expect(button('Replace screenshot')).toBeVisible();
 await expect(verified).toHaveCount(0);
 await expect(button('I submitted this myself')).toHaveCount(0);
 await expect(question).toBeHidden();
 expect(await page.getByText('Form answers',{exact:true}).evaluate(el=>getComputedStyle(el).listStylePosition)).toBe('inside');
 expect(await page.locator('.receipt-status').evaluate(el=>{
   const probe=document.createElement('span');
   probe.style.backgroundColor='var(--amber-bg)';
   el.append(probe);
   const expected=getComputedStyle(probe).backgroundColor;
   probe.remove();
   return getComputedStyle(el).backgroundColor===expected;
 })).toBe(true);
 await expect(card).toContainText('1 awaiting receipt');
 await capture('pending');
 await disclosure.click();
 await expect(recorded.getByText('Platform',{exact:true})).toBeVisible();
 await disclosure.click();
 await page.getByText('Form answers',{exact:true}).click();
 await expect(question).toBeVisible();
 await page.getByText('Form answers',{exact:true}).click();
 await page.getByText('Record outcome',{exact:true}).click();
 const skipRole=page.getByRole('dialog').getByRole('button',{name:'Skip',exact:true});
 await expect(skipRole).toHaveCount(0);
 const evidence=page.getByLabel('What confirms the outcome?');
 await evidence.fill('Receipt');
 await expect(button('Confirmed received')).toBeDisabled();
 await expect(button('Confirmed failed')).toBeDisabled();
 await expect(page.getByText('3 more characters needed.')).toBeVisible();
 await evidence.fill('Your application has been received.');
 await expect(button('Confirmed failed')).toBeEnabled();
 await page.setViewportSize({width:390,height:690});
 const reply=button('Confirmed received');
 const outcomes=[];
 page.on('request',r=>{if(r.url().endsWith('/reconcile'))outcomes.push(r.postDataJSON().outcome)});
 await reply.dblclick();
 await expect(page.locator('dialog .badge')).toHaveText('Applied');
 await expect(skipRole).toHaveCount(0);
 expect(outcomes).toEqual(['received']);
 await expect(button('Check now')).toHaveCount(0);
 await page.keyboard.press('Escape');
 await expect(card).toContainText('3 need your attention');
 await expect(card).toContainText('1 confirmed');
 await rows.first().click();
 await button('I submitted this myself').click();
 await page.getByText('Record outcome',{exact:true}).click();
 await evidence.fill('The employer explicitly said the application failed.');
 await page.setViewportSize({width:1440,height:900});
 await button('Confirmed failed').click();
 await expect(page.locator('dialog .badge')).toHaveText('Review');
 await expect(skipRole).toBeEnabled();
 expect(outcomes).toEqual(['received','not_received']);
 await expect(button('Check now')).toHaveCount(0);
 await page.keyboard.press('Escape');
 await expect(card.locator('.daily-counts')).toHaveCount(0);
 const totals=await page.evaluate(()=>fetch('/api/state?scope=today').then(r=>r.json()).then(s=>s.batch));
 expect(totals).toMatchObject({selected:4,attempted:2,confirmed:1,blocked:3});
 // The earlier batch is finished. Only the role just answered may restart.
 await button('All 5 roles').click();
 await rows.filter({hasText:'Example 4'}).click();
 await expect(button('Add screenshot')).toHaveCount(0);
 await page.getByPlaceholder(/Write naturally/).fill('Yes');
 await button('Answer and continue').click();
 await expect(page.getByPlaceholder(/Write naturally/)).toHaveCount(0);
 await page.keyboard.press('Escape');
 await expect.poll(()=>page.evaluate(async()=>{
   const current=await fetch('/api/state?scope=today').then(r=>r.json());
   return [current.batch.state,current.batch.items.map(i=>i.company),
     current.activity.filter(e=>e.kind==='fixture_resumed').length,current.preferences.paused];
 }),{timeout:20000}).toEqual(['finished',state.batch.items.map(i=>i.company),1,true]);
 await page.reload();
 await expect(card).toContainText('3 need your attention');
 await expect(button('Next 40')).toBeDisabled();
 await button('All 5 roles').click();
 await expect(rows.filter({hasText:'Example 4'})).toContainText('Agent issue');
 await rows.filter({hasText:'Example 4'}).click();
 await expect(proof).toHaveCount(0);
 await button('Add screenshot').focus();
 await page.evaluate(async()=>{
   const blob=await (await fetch('/api/evidence/sample.png')).blob();
   const clipboardData=new DataTransfer();
   clipboardData.items.add(new File([blob],'paste.png',{type:'image/png'}));
   document.activeElement.dispatchEvent(new ClipboardEvent('paste',{clipboardData,bubbles:true,cancelable:true}));
 });
 await savePhoto.click();
 await verified.check();
 const pasted=await proof.getAttribute('href');
 await button('I submitted this myself').click();
 await expect(page.locator('dialog .badge').first()).toHaveText('Applied');
 await expect(proof).toHaveAttribute('href',pasted);
 await expect(button('Replace screenshot')).toBeVisible();
 await page.keyboard.press('Escape');
 await button('Back to recap').click();
 await expect(card).toContainText('2 confirmed');
 const skippedFrom=[];
 for(let left=2;left>0;left--){
   await expect(button('Next 40')).toBeDisabled();
   await rows.first().click();
   const dialog=page.getByRole('dialog');
   skippedFrom.push(await dialog.locator('.badge').first().innerText());
   await skipRole.click();
   await expect(dialog.locator('.badge').first()).toHaveText('Skipped');
   await page.keyboard.press('Escape');
   await expect(rows).toHaveCount(Math.min(2,left-1));
 }
 expect(skippedFrom).toContain('Review');
 await expect(card).toContainText('Batch complete');
 await expect(button('Next 40')).toBeEnabled();
 await button('Next 40').click();
 await expect(card).toContainText('No qualifying roles found',{timeout:20000});
 const one={...state.batch,selected:1,blocked:1,items:[{...state.batch.items.find(i=>i.stage==='agent_issue'),stage:'agent_issue',last_submission:'submission_prevented'}]};
 let batch=one;
 await page.route('**/api/state*',route=>route.fulfill({json:{...state,batch}}));
 await page.reload();
 await expect(rows).toHaveCount(1);
 await expect(rows).toContainText('Stopped before sending');
 await expect(rows.locator('.batch-tag')).toHaveText('Review form');
 await expect(card).toContainText('1 needs your attention');
 await expect(card.locator('.batch-footer')).toHaveCount(0);
 await check('single-role');
 // A receipt can arrive while both the image and the form answers are unsaved.
 const fixtureIssue=await page.request.post(url+'/fixture/issue');
 expect(fixtureIssue.ok()).toBe(true);
 const receiptId=await fixtureIssue.json();
 batch={...one,items:[{...one.items[0],id:receiptId}]};
 await page.reload();
 await rows.first().click();
 await button('Record answer').click();
 await question.fill('Preferred schedule?');
 await used.fill('Mornings');
 await choosePhoto('Add screenshot');
 expect((await page.request.post(url+'/fixture/receipt/'+receiptId)).ok()).toBe(true);
 await page.evaluate(()=>document.dispatchEvent(new Event('visibilitychange')));
 await expect(page.locator('dialog .badge').first()).toHaveText('Applied');
 await expect(page.getByText('Application was not sent')).toHaveCount(0);
 await expect(button('I submitted this myself')).toHaveCount(0);
 await expect(used).toHaveValue('Mornings');
 await expect(used).toBeVisible();
 await expect(question).toHaveValue('Preferred schedule?');
 await savePhoto.click();
 await expect(proof).toBeVisible();
 await button('Save answer').click();
 await expect(disclosure).toContainText('1');
 await page.keyboard.press('Escape');
 await rows.first().click();
 await expect(proof).toBeVisible();
 await disclosure.click();
 await expect(recorded.getByText('Mornings')).toBeVisible();
 await capture('applied-evidence');
 await page.keyboard.press('Escape');
 // The receipt can also beat a report click while an older detail response is on screen.
 await page.route('**/api/jobs/'+receiptId,async route=>{
   const response=await route.fetch();
   const data=await response.json();
   await route.fulfill({response,json:{...data,status:'needs_you',workflow_group:'agent_issue',submission_state:'none'}});
 },{times:1});
 await rows.first().click();
 await button('I submitted this myself').click();
 await expect(page.locator('dialog .badge').first()).toHaveText('Applied');
 await expect(page.getByText(/Receipt already confirmed/)).toBeVisible();
 await expect(button('I submitted this myself')).toHaveCount(0);
 expect(errors.splice(0)).toEqual([url+'/api/jobs/'+receiptId+'/reported 400']);
 await page.keyboard.press('Escape');
 const stages=['needs_input','agent_issue','unconfirmed','applied','networking_hold','review','finding_contacts','ready','skipped'];
 batch={...state.batch,blocked:5,today:false,confirmed:1,selected:stages.length,items:stages.map((stage,i)=>({
   ...one.items[0],stage,id:String(i),title:'Engineer '+i,company:'Employer '+i,last_submission:null,
   blocks_next:['needs_input','agent_issue','review','finding_contacts','ready'].includes(stage),research_blocked:stage==='finding_contacts',
   submission_state:stage==='applied'?'confirmed':stage==='unconfirmed'?'pending':'none'
 }))};
 await page.reload();
 await expect(card).toContainText('5 need your attention');
 await expect(rows.locator('.batch-tag')).toHaveText(['Answer','Review form']);
 await expect(card).toContainText('1 confirmed · 1 awaiting receipt');
 await check('next-actions');
 for(const width of [390,1440]){
   await page.setViewportSize({width,height:760});
   await button('All 9 roles').click();
   await expect(card).toContainText('1–4 of 9');
   await expect(rows.locator('.batch-tag')).toHaveText(['Needs answer','Agent issue','Review','Research blocked']);
   await button('Next').click();
   await expect(card).toContainText('5–8 of 9');
   await button('Next').click();
   await expect(rows).toHaveCount(1);
   await expect(card).toContainText('9 of 9');
   await expect(button('Next')).toBeDisabled();
   await button('Previous').click();
   await expect(card).toContainText('5–8 of 9');
   expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
   await button('Back to recap').click();
   await expect(button('Next 40')).toBeDisabled();
 }
 batch={...batch,can_start:true,blocked:0,items:batch.items.filter(j=>!j.blocks_next)};
 await page.reload();
 await expect(card).toContainText('No action needed');
 await expect(card).toContainText('1 confirmed · 1 awaiting receipt');
 await expect(button('Start session')).toBeEnabled();
 await expect(rows).toHaveCount(0);
 expect(errors).toEqual([]);
 console.log('Daily browser passed',directory);
} catch(e){console.error(output,directory);throw e}
finally{await browser?.close();server.kill()}

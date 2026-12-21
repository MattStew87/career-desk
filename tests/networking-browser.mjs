import {fixturePort, waitForDashboard} from './fixture.mjs';
import {chromium,expect} from '@playwright/test';
import {spawn,execFileSync} from 'node:child_process';
import {mkdir} from 'node:fs/promises';
import path from 'node:path';
const root=process.cwd(),directory=path.join(root,'.test-output','networking-ui-'+Date.now()),port=await fixturePort();
await mkdir(directory,{recursive:true});
const server=spawn(path.join(root,'.venv/bin/python'),['-B','-c',`
import sys,uvicorn
from pathlib import Path
from app.api import create_app
from app import networking as n, hunter, contact_email, openenrich
async def public(url):
 return {'url':url,'links':[],'text':''}
async def local(store,person):
 if person['name']=='Ada Example':
  raise openenrich.SiteRestricted
 if person['name']=='Other Contact':
  return {'address':'other.contact@delta.test','source_url':'https://delta.test/team','quote':'OpenEnrich · Public'}
contact_email.public_read=public
openenrich.find=local
async def account(key):
 assert key=='fixture-value'
async def finder(store,key,person):
 assert key=='fixture-value' and person['name']=='Ada Example'
 return {'address':'ada@example.org','quote':'Hunter · Inferred','source_url':hunter.FINDER}
hunter.validate=account
hunter.find=finder
from app.store import now
app=create_app(Path(sys.argv[1]),run_worker=False,bootstrap=False)
s=app.state.store;s.set('networking_installed',True)
s.set('preferences',{'paused':True,'provider':'codex_only','model_codex':'gpt-6.1-sol'})
s.set('research_browser_mode','research')
s.execute('INSERT INTO message VALUES(?,?,?,?,?,?,?,?,?,?)',('booking','thread','Recruiter <r@example.com>','Booking confirmed','Call details',now(),None,'interview','{}',1))
s.execute('INSERT INTO message VALUES(?,?,?,?,?,?,?,?,?,?)',('invite','thread2','Recruiter <r@example.com>','Calendar invitation','Calendar details',now(),None,'interview','{}',1))
s.execute('INSERT INTO message VALUES(?,?,?,?,?,?,?,?,?,?)',('instructions','thread3','Coordinator <c@example.com>','Call instructions','Bring your questions',now(),None,'interview','{}',1))
s.task('interview','Attend the call','Meeting',details={'message_id':'booking','message_ids':['booking','invite','instructions','booking']})
uncertain,_=s.upsert_job({'company':'Unconfirmed Example','title':'Engineer','status':'uncertain','submission_state':'pending'})
s.execute("UPDATE message SET job_id=? WHERE id='booking'",(uncertain,))
s.task('submission_uncertain','Submission not confirmed','Awaiting evidence',uncertain,priority=1)
for site in ('linkedin','indeed'):s.execute("INSERT INTO research_connection(site,state,last_checked) VALUES(?,'connected',?)",(site,now()))
jid,_=s.upsert_job({'company':'Example Company','title':'AI Engineer','status':'matched'})
s.update_job(jid,fit={'decision':'match','score':90,'networking':{'score':85,'essential_gap':False}})
n.ensure(s,jid)
p={'name':'Ada Example','role':'AI Team Lead','company':'Example Company','url':'https://www.linkedin.com/in/ada-example','priority':1,'reason':'Leads the relevant AI team','angle':'Discuss integration work','sources':[{'url':'https://example.org/team','quote':'Leads AI integration work across the relevant product team. '*90,'checked_at':now()}]}
n.complete(s,s.one('SELECT * FROM research_run'),[p])
contact_email.save(s,s.one('SELECT id FROM person')['id'],None,'retry')
other,_=s.upsert_job({'company':'Other Company','title':'Data Engineer','status':'matched'})
s.update_job(other,fit={'decision':'match','score':90,'networking':{'score':85}})
n.add_person(s,{'name':'Other Contact','role':'Engineer','company':'Other Company','url':'https://example.org/other','sources':[{'url':'https://example.org/other','context':'Other Contact at Other Company.'}]},job_id=other)
for i in range(35):n.add_person(s,{'name':'List Contact '+str(i),'role':'Engineer','company':'Other Company','url':'https://example.org/person/'+str(i)},job_id=other)
n.hold_for_contact(s,other)
from app.proactive import conversations
with s.connect(True) as db:
 pid=db.execute("SELECT id FROM person WHERE name='List Contact 1'").fetchone()[0]
 conversations.record(db,pid,'contacted',channel='job')
 db.execute("UPDATE network_event SET created_at=? WHERE person_id=?",(now()-8*86400,pid))
from app.sessions.schema import activate
from app.roles import VERSION
activate(s)
# Replay an incoming receipt through Gmail ingestion and matching before opening the dashboard.
import asyncio,base64,httpx
from app.mail import Gmail,classify_known_mail
sound,_=s.upsert_job({'company':'Fixture Sound','title':'Software Engineer, Data Tools','status':'applied','submission_state':'confirmed','applied_at':now()})
s.event('submitting','Submit started',sound)
s.set('gmail_history','10')
s.set('profile',{'email':'fixture@example.org'})
s.set('gmail_email','fixture@example.org')
s.set('receipt_search_at',now())
gmail=Gmail(s)
async def inbound(method,endpoint,**kwargs):
 assert method=='GET'
 if endpoint=='/history':
  return httpx.Response(200,request=httpx.Request(method,endpoint),json={'historyId':'11','history':[{'messagesAdded':[{'message':{'id':'music'}}]}]})
 assert endpoint=='/messages/music'
 body='Thank you for your interest in the Software Engineer, Data Tools role at Fixture Sound. We received your application.'
 headers=[{'name':'From','value':'notifications@greenhouse-mail.io'},{'name':'Subject','value':'🎵 Thanks for applying to Fixture Sound, Candidate'}]
 return httpx.Response(200,request=httpx.Request(method,endpoint),json={'threadId':'music','internalDate':int(now()*1000),'payload':{'headers':headers,'mimeType':'text/plain','body':{'data':base64.urlsafe_b64encode(body.encode()).decode()}}})
gmail.request=inbound
asyncio.run(gmail.sync())
classify_known_mail(s)
assert s.one("SELECT job_id FROM message WHERE id='music'")['job_id']==sound
s.execute("INSERT INTO daily_batch(id,day,state,started,ended,profile_version) VALUES('previous','2025-01-01','finished',?,?,?)",(now()-30,now(),VERSION))
s.execute("INSERT INTO batch_item(batch_id,job_id,approved) VALUES('previous',?,1)",(jid,))
for position,company in enumerate(['Skip Example','Retry Example','Apply Example'],1):
 blocked,_=s.upsert_job({'company':company,'title':'Engineer','status':'matched'})
 s.update_job(blocked,fit={'decision':'match','score':91,'networking':{'score':88}})
 s.execute("INSERT INTO batch_item(batch_id,job_id,approved,position) VALUES('previous',?,1,?)",(blocked,position))
 state='pending' if company=='Apply Example' else 'blocked'
 s.execute("INSERT INTO networking_job(job_id,state,fingerprint,updated_at) VALUES(?,?,?,?)",(blocked,state,n.fingerprint(s.job(blocked)),now()))
async def decide(purpose,*args,**kwargs):
 assert purpose=='networking_draft'
 return {'message':'Where do you draw the line between offering a suggestion and letting the AI take action? Could we talk about that for 15 minutes next week?', 'evidence_quote':'Leads AI integration work'}
app.state.ai.decide=decide
async def read_fixture(*args,**kwargs):
 return {'links':[], 'text':'', 'url':kwargs['url']}
app.state.worker.research.client.call=read_fixture
uvicorn.run(app,host='127.0.0.1',port=int(sys.argv[2]))
`,directory,String(port)],{cwd:root,stdio:['ignore','ignore','pipe']});
let err='';server.stderr.on('data',b=>err+=b);
let browser;
try{
 await waitForDashboard(server,port).catch(e=>{throw new Error(e.message+' '+err)});
 browser=await chromium.launch({executablePath:'/usr/bin/google-chrome',headless:true});
 const page=await browser.newPage({viewport:{width:1440,height:1000}});await page.emulateMedia({reducedMotion:'reduce'});const errors=[];page.on('pageerror',e=>errors.push(e.message));
 await page.goto(`http://127.0.0.1:${port}`);await page.getByLabel('Dashboard password').fill('networking-test-password');await page.getByLabel('Confirm password').fill('networking-test-password');await page.getByRole('button',{name:'Create workspace'}).click();
 await page.goto(`http://127.0.0.1:${port}/#settings/connections`);
 const account=page.locator('details.account-row').filter({hasText:'Hunter.io'});
 await account.locator('summary').click();
 await page.setViewportSize({width:390,height:844});
 const key=account.getByLabel('Hunter API key',{exact:true});
 await expect(key).toHaveAttribute('type','password');
 await key.fill('fixture-value');
 await account.getByRole('button',{name:'Connect Hunter'}).click();
 await expect(account.getByText(/Connected · Free plan only/)).toBeVisible();
 await expect(account.getByLabel('Replacement Hunter API key')).toHaveValue('');
 await account.scrollIntoViewIfNeeded();
 expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
 await page.screenshot({path:path.join(directory,'hunter-phone.png')});
 await page.setViewportSize({width:1440,height:1000});
 await page.goto(`http://127.0.0.1:${port}/#settings/networking`);
 await expect(page.getByLabel('Contacts per job',{exact:true})).toHaveValue('5');
 await expect(page.getByLabel('Research pages per job',{exact:true})).toHaveValue('40');
 await expect(page.getByLabel(/Model calls per/)).toHaveCount(0);
 await expect(page.getByLabel('General runs per day')).toHaveCount(0);
 const alumni=page.getByLabel('Prioritize alumni of');
 await alumni.fill('Example University');
 await page.getByRole('button',{name:'Save networking settings'}).click();
 await expect(page.getByText('Networking settings saved')).toBeVisible();
 await page.reload();
 await expect(alumni).toHaveValue('Example University');
 await page.goto(`http://127.0.0.1:${port}/#settings/preferences`);
 await expect(page.getByLabel('Also consider hybrid and on-site roles in Boston, MA')).not.toBeChecked();
 await page.getByLabel('Also consider hybrid and on-site roles in Boston, MA').check();
 await page.getByLabel('Also consider hybrid and on-site roles in Washington, DC').check();
 await page.getByRole('button',{name:'Save preferences',exact:true}).click();
 await page.reload();
 await expect(page.getByLabel('Also consider hybrid and on-site roles in Washington, DC')).toBeChecked();
 await page.getByRole('link',{name:'People',exact:true}).click();
 await page.getByRole('tab',{name:'Job contacts',exact:true}).click();
 await expect(page.getByRole('heading',{name:'People',exact:true})).toHaveCount(1);
 await expect(page.getByRole('button',{name:'Add job',exact:true})).toHaveCount(0);
 await expect(page.getByRole('button',{name:'Add person',exact:true})).toHaveCount(0);
 await page.getByRole('button',{name:/Ada Example/}).click();
 await expect(page.getByRole('heading',{name:'Ada Example'})).toBeVisible();
 // The contact must scroll immediately while the long people list stays put.
 const contactPanel=page.getByRole('region',{name:'Contact: Ada Example'});
 await contactPanel.getByRole('button',{name:'Find work email'}).click();
 await expect(contactPanel.getByText('Hunter · Inferred · Valid mailbox')).toBeVisible();
 await expect(contactPanel.getByRole('link',{name:'ada@example.org'})).toHaveAttribute('href','mailto:ada@example.org');
 await expect(contactPanel.getByRole('link',{name:'View source',exact:true})).toHaveCount(0);
 await expect(contactPanel.getByLabel('Contact note')).toHaveCount(0);
 await expect(contactPanel.getByRole('link',{name:'View profile'})).toHaveAttribute('href',/linkedin.com\/in\/ada-example/);
 await contactPanel.getByText('Research sources',{exact:true}).click();
 for(const [width,height] of [[1920,1080],[2560,1440],[1440,650]]){
  await page.setViewportSize({width,height});
  await contactPanel.evaluate(el=>{el.scrollTop=0});
  await expect.poll(()=>contactPanel.evaluate(el=>el.getBoundingClientRect().bottom<=innerHeight)).toBe(true);
  const list=page.getByRole('region',{name:'People list'});
  expect(await list.evaluate(el=>el.scrollHeight>el.clientHeight)).toBe(true);
  await list.evaluate(el=>{el.scrollTop=0});
  const outer=await page.evaluate(()=>scrollY),box=await contactPanel.boundingBox();
  const [content,visible]=await contactPanel.evaluate(el=>[el.scrollHeight,el.clientHeight]);
  expect(content).toBeGreaterThan(visible);
  await page.mouse.move(box.x+box.width/2,box.y+80);await page.mouse.wheel(0,450);
  await expect.poll(()=>contactPanel.evaluate(el=>el.scrollTop)).toBeGreaterThan(0);
  expect(await page.evaluate(()=>scrollY)).toBe(outer);
  expect(await list.evaluate(el=>el.scrollTop)).toBe(0);
  await contactPanel.evaluate(el=>{el.scrollTop=el.scrollHeight});await page.mouse.wheel(0,500);
  await page.waitForTimeout(150);
  expect(await page.evaluate(()=>scrollY)).toBe(outer);
 }
 await page.setViewportSize({width:1440,height:1000});
 await contactPanel.evaluate(el=>{el.scrollTop=0});
 await contactPanel.getByText('Research sources',{exact:true}).click();
 const stage=page.getByLabel('Conversation status',{exact:true}).last();
 await expect(stage).toHaveValue('ready');
 const stages=['Ready','Contacted','Replied','Scheduled','Completed','Opportunity','Closed','Skipped'];
 await expect(stage.locator('option')).toHaveText(stages);
 for(const value of ['skipped','ready','scheduled','completed','opportunity']){
  await stage.selectOption(value);
  await expect(stage).toHaveValue(value);
 }
 await expect(page.getByText('Notes & referral',{exact:true})).toHaveCount(0);
 await expect(page.getByLabel('Message draft')).toHaveValue(/Hi Ada,[\s\S]+15 minutes next week\?/);
 await page.getByRole('button',{name:'Example Company · AI Engineer',exact:true}).click();
 await expect(page.getByRole('heading',{name:'Networking hold'})).toBeVisible();
 await expect(page.locator('.networking-job')).toContainText('Priority 1');
 const contactLink=page.locator('.networking-job').getByRole('link',{name:/Ada Example/});
 await expect(contactLink).toHaveAttribute('href',/#people\/job\/.+\/.+/);
 await contactLink.click();
 await expect(page.getByRole('dialog')).toHaveCount(0);
 await expect(page.locator('.people-job-focus')).toContainText('Example Company · AI Engineer');
 await expect(page.getByRole('region',{name:'People list'}).getByRole('button')).toHaveCount(1);
 await expect(page.getByRole('region',{name:'Contact: Ada Example'})).toBeVisible();
 await expect(page.getByLabel('Message draft')).toHaveValue(/Hi Ada,[\s\S]+15 minutes next week\?/);
 await page.reload();
 await expect(page.getByRole('region',{name:'Contact: Ada Example'})).toBeVisible();
 await expect(page.getByLabel('Conversation status',{exact:true})).toHaveValue('opportunity');
 await expect(page.getByLabel('Message draft')).toHaveValue(/Hi Ada,[\s\S]+15 minutes next week\?/);
 await page.screenshot({path:path.join(directory,'contact-desktop.png'),fullPage:true});
 await page.setViewportSize({width:390,height:844});
 await page.screenshot({path:path.join(directory,'contact-mobile.png'),fullPage:true});
 expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
 await page.setViewportSize({width:1440,height:1000});
 await page.getByRole('button',{name:'Example Company · AI Engineer',exact:true}).click();
 const resume=page.getByRole('button',{name:'Resume this application',exact:true});
 const release=page.getByRole('button',{name:'Release networking hold',exact:true});
 await expect(release).toBeVisible();
 await expect(page.getByRole('button',{name:'Find another contact'})).toHaveCount(0);
 await expect(resume).toHaveCount(0);
 await release.click();
 await expect(page.getByRole('heading',{name:'Networking hold released'})).toBeVisible();
 await expect(resume).toBeVisible();
 const today=await page.evaluate(()=>fetch('/api/state?scope=today').then(r=>r.json()));
 expect(today.batch).toMatchObject({id:'previous',state:'finished'});
 expect(today.preferences.paused).toBe(true);
 await page.getByRole('button',{name:'Close',exact:true}).last().click();
 await page.getByRole('link',{name:'People',exact:true}).click();
 await page.getByRole('tab',{name:'Job contacts',exact:true}).click();
 await expect(page.locator('.people-job-focus')).toHaveCount(0);
 await expect(page.getByRole('region',{name:'People list'}).getByRole('button').filter({hasText:'Ada Example'})).toBeVisible();
 await expect(page.getByRole('tab',{name:'General networking',exact:true})).toHaveCount(0);
 await expect(page.getByRole('button',{name:'Resume applications',exact:true})).toHaveCount(0);
 expect(await page.evaluate(()=>fetch('/api/state?scope=today').then(r=>r.json()).then(s=>s.preferences.paused))).toBe(true);
 await page.screenshot({path:path.join(directory,'people-desktop.png'),fullPage:true});
 await page.setViewportSize({width:390,height:844});await page.waitForTimeout(300);await page.screenshot({path:path.join(directory,'people-mobile.png'),fullPage:true});
 expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
 await page.setViewportSize({width:1440,height:1000});
 const filter=page.getByLabel('Filter by conversation status');
 await expect(filter.locator(':scope > option')).toHaveText(['Active job contacts',...stages]);
 await filter.selectOption('due');
 const dueContact=page.getByRole('button',{name:/List Contact 1 .*Contacted.*Follow-up due/});
 await dueContact.click();
 await expect(stage).toHaveValue('contacted');
 await page.getByRole('button',{name:'Mark follow-up sent'}).click();
 await expect(dueContact).toHaveCount(0);
 await expect(page.getByRole('button',{name:'Mark follow-up sent'})).toHaveCount(0);
 await expect(stage).toHaveValue('contacted');
 await stage.selectOption('closed');
 await expect(stage).toHaveValue('closed');
 await filter.selectOption('closed');
 const closed=page.getByRole('button',{name:/List Contact 1 .*Closed/});
 await expect(closed).toBeVisible();
 await page.getByRole('tab',{name:'Past job contacts'}).click();
 await closed.click();
 await page.reload();
 await expect(stage).toHaveValue('closed');
 for(const [width,height] of [[1440,1000],[390,844]]){
  await page.setViewportSize({width,height});
  const panel=page.getByRole('region',{name:'Contact: List Contact 1'});
  await expect(panel.locator('.net-history')).toBeVisible();
  await panel.scrollIntoViewIfNeeded();
  const gap=await panel.evaluate(el=>el.querySelector('.net-history').getBoundingClientRect().top-el.querySelector('.person-meta').getBoundingClientRect().bottom);
  expect(gap).toBeGreaterThanOrEqual(14);
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
  await page.screenshot({path:path.join(directory,'closed-'+width+'.png')});
 }
 await page.locator('.net-history summary').click();
 await expect(page.locator('.net-history strong')).toHaveText(['Closed','Follow-up sent','Contacted']);
 await stage.selectOption('replied');
 await expect(stage).toHaveValue('replied');
 await page.setViewportSize({width:1440,height:1000});
 await page.getByRole('tab',{name:'Job contacts',exact:true}).click();
 await filter.selectOption('replied');
 await expect(page.getByRole('button',{name:/List Contact 1 .*Replied/})).toBeVisible();
 await filter.selectOption('');
 await page.getByRole('button',{name:/Other Contact/}).click();
 await page.getByRole('button',{name:'Find work email'}).click();
 await expect(page.getByText('OpenEnrich · Published on employer site')).toBeVisible();
 await expect(page.getByRole('link',{name:'View source',exact:true})).toHaveAttribute('href','https://delta.test/team');
 await expect(page.getByText('Needs context',{exact:true})).toBeVisible();
 await expect(page.getByLabel('Message draft')).toHaveValue('');
 await expect(page.getByLabel('Message draft')).not.toHaveValue(/AI into the product/);
 await page.getByLabel('Message draft').fill('My own introduction');
 await page.getByRole('button',{name:'Personalize',exact:true}).click();
 await expect(page.getByText(/Kept your draft/)).toBeVisible();
 await expect(page.getByLabel('Message draft')).toHaveValue('My own introduction');
 await page.evaluate(()=>{location.hash='applications/unconfirmed'});
 await page.getByRole('button').filter({hasText:'Unconfirmed Example'}).first().click();
 await page.getByRole('button',{name:'Messages',exact:true}).click();
 await page.getByRole('button',{name:/Booking confirmed/}).click();
 await expect(page.getByText('Call details',{exact:true})).toBeVisible();
 await expect(page.getByText('Calendar details')).toHaveCount(0);
 await expect(page.getByText(/Thanks for applying to Fixture Sound/)).toHaveCount(0);
 await page.keyboard.press('Escape');
 await expect(page.getByText('Call details',{exact:true})).toHaveCount(0);
 await page.keyboard.press('Escape');
 await expect(page.getByRole('dialog')).toHaveCount(0);
 await page.evaluate(()=>{location.hash='applications/applied'});
 await page.getByRole('button').filter({hasText:'Fixture Sound'}).first().click();
 await page.getByRole('button',{name:'Messages',exact:true}).click();
 await page.getByRole('button',{name:/Thanks for applying to Fixture Sound/}).click();
 await expect(page.getByText(/Thank you for your interest in the Software Engineer, Data Tools role/)).toBeVisible();
 await page.screenshot({path:path.join(directory,'receipt.png')});
 await page.keyboard.press('Escape');
 await page.reload();
 await page.goto(`http://127.0.0.1:${port}/#settings/connections`);
 await account.locator('summary').click();
 await account.getByRole('button',{name:'Disconnect Hunter'}).click();
 await expect(key).toBeVisible();
 await page.goto(`http://127.0.0.1:${port}/#today`);
 await expect(page.getByRole('button',{name:'Next 40'})).toBeDisabled();
 await page.locator('.batch-row').filter({hasText:'Skip Example'}).click();
 const detail=page.getByRole('dialog');
 const retry=detail.getByRole('button',{name:'Try again',exact:true});
 await expect(retry).toBeVisible();
 await expect(detail.getByRole('button',{name:'Apply without networking'})).toBeVisible();
 const skip=detail.getByRole('button',{name:'Skip',exact:true});
 await expect(skip).toBeVisible();
 await expect(detail.getByRole('button',{name:'Resume this application'})).toHaveCount(0);
 await skip.click();
 await expect(detail.locator('.badge').first()).toHaveText('Skipped');
 await page.keyboard.press('Escape');
 await page.setViewportSize({width:390,height:844});
 await page.locator('.batch-row').filter({hasText:'Retry Example'}).click();
 const requests=[];
 page.on('request',r=>{if(r.method()==='POST'&&/networking\/(retry|release)|batches\/continue/.test(r.url()))requests.push(r.url().split('/').pop())});
 await retry.click();
 await expect(detail.getByRole('heading',{name:'Contact search queued'})).toBeVisible();
 await expect(resume).toHaveCount(0);
 await expect(retry).toHaveCount(0);
 await page.keyboard.press('Escape');
 await page.reload();
 const daily=page.getByRole('region',{name:'Daily session'});
 await expect(daily).toHaveAttribute('data-phase','applying');
 await daily.getByText('Unfinished roles').click();
 await daily.getByRole('button').filter({hasText:'Apply Example'}).click();
 await expect(resume).toHaveCount(0);
 await expect(retry).toBeVisible();
 await detail.getByRole('button',{name:'Apply without networking'}).click();
 await expect(detail.locator('.badge').first()).toHaveText('Ready');
 await expect(resume).toHaveCount(0);
 const latest=await page.evaluate(()=>fetch('/api/state?scope=today').then(r=>r.json()));
 expect(latest.preferences.paused).toBe(false);
 expect(latest.batch.items.map(i=>i.stage)).toEqual(['skipped','finding_contacts','ready']);
 expect(requests).toEqual(['retry','release']);
 expect(errors).toEqual([]);console.log(JSON.stringify({result:'passed',directory,checks:['job-only contacts','manual referral does not release hold','copy-only draft','explicit job release','paused application state preserved','mobile layout']}));
}finally{await browser?.close();server.kill('SIGTERM')}

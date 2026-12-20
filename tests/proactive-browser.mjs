import {fixturePort,waitForDashboard} from './fixture.mjs';
import {chromium,expect} from '@playwright/test';
import {spawn} from 'node:child_process';
import {mkdir} from 'node:fs/promises';
import path from 'node:path';

const directory=path.resolve('.test-output','proactive-'+Date.now()),port=await fixturePort();
await mkdir(directory,{recursive:true});
const server=spawn(path.resolve('.venv/bin/python'),['-B','-c',`
import sys,uvicorn
from pathlib import Path
from app.api import create_app
from app.store import now,dump
from app import contact_email,hunter
from app.proactive import conversations
app=create_app(Path(sys.argv[1]),run_worker=False,bootstrap=False)
s=app.state.store
s.set('preferences',{'paused':True})
s.set('research_browser_mode','research')
for site in ('linkedin','indeed'):s.execute("INSERT INTO research_connection(site,state,last_checked) VALUES(?,'connected',?)",(site,now()))
async def forbidden(*a,**kw):raise AssertionError("No paid providers in this fixture")
hunter.find=hunter._get=forbidden
class Drafts:
 async def regenerate(self,p):
  return {**p,'initial':'Revised invitation for '+p['name']}
app.state.worker.proactive.pipeline=Drafts
t=now()-10*86400
names=['Ada Example','Sam Example','Lee Example','Riley Example']
for run in ('previous','recent'):
 s.execute("INSERT INTO network_session(id,state,goal,created_at,prepared) VALUES(?,'finished',50,?,?)",(run,t if run=='previous' else t+86400,50 if run=='previous' else 2))
for i in range(52):
 pid='fixture'+str(i)
 name=names[i] if i<len(names) else 'Example '+str(i)
 method=['email','connect','direct','premium'][i%4]
 sources=[{'url':'https://example.org/team','quote':name+' built an internal search tool.'}]
 s.execute("INSERT INTO person(id,name,role,company,url,sources,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)",
  (pid,name,'AI Product Engineer' if i%2==0 else 'Data Engineer','Example Studio '+str(i),'https://www.linkedin.com/in/example-'+str(i),dump(sources),t,t))
 s.execute("""INSERT INTO network_pick(person_id,session_id,score,category,affiliations,method,audience,why,initial,followup,subject,linkedin,created_at,updated_at)
 VALUES(?,?,?,?,?,?,'relationship',?,?,?,?,?,?,?)""",
  (pid,'previous' if i<50 else 'recent',98-i//2,'Applied AI' if i%2==0 else 'Data',dump(['Example University'] if i%2==0 else []),method,
   'Built a search tool that gives engineering teams one place to find incident reports.',
   'Hi '+name+', how did you measure whether incident search was helping engineers? Could we talk for 15 minutes?',
   'Still curious about your work on incident search. Would next week work?', 'Your incident search project','Hi '+name+', could we connect about incident search?',t,t))
 if method=='email':contact_email.save(s,pid,{'address':'contact'+str(i)+'@example.org','source_url':sources[0]['url'],'quote':'Public'})
s.execute("UPDATE network_pick SET linkedin_method='direct' WHERE person_id='fixture0'")
jid,_=s.upsert_job({'company':'Fixture','title':'Engineer','status':'matched'})
s.update_job(jid,fit={'decision':'match','networking':{'score':85}})
s.execute("INSERT INTO job_person(job_id,person_id) VALUES(?,'fixture3')",(jid,))
s.execute("INSERT INTO networking_job(job_id,state,fingerprint,updated_at) VALUES(?,'held','fit',1)",(jid,))
with s.connect(True) as db:
 conversations.record(db,'fixture3','contacted','premium','Earlier note')
 db.execute("UPDATE network_event SET created_at=?",(t,))
uvicorn.run(app,host='127.0.0.1',port=int(sys.argv[2]))
`,directory,String(port)],{stdio:['ignore','ignore','inherit']});
let browser;
try{
 await waitForDashboard(server,port);
 browser=await chromium.launch({executablePath:'/usr/bin/google-chrome',headless:true});
 const page=await browser.newPage({viewport:{width:1440,height:980},permissions:['clipboard-read','clipboard-write']});
 const errors=[],calls=[];
 page.on('pageerror',e=>errors.push(e.message));
 page.on('request',r=>calls.push(new URL(r.url()).pathname));
 const button=name=>page.getByRole('button',{name,exact:true});
 const capture=async name=>{
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
  await page.screenshot({path:path.join(directory,name+'.png'),animations:'disabled'});
 };
 await page.goto('http://127.0.0.1:'+port);
 await page.getByLabel('Dashboard password').fill('fixture-passphrase');
 await page.getByLabel('Confirm password').fill('fixture-passphrase');
 await button('Create workspace').click();
 await page.setViewportSize({width:768,height:900});
 await page.route('**/api/networking?*',async route=>{
  const response=await route.fetch();
  await route.fulfill({response,json:{...await response.json(),session:null}});
 },{times:1});
 await page.getByRole('link',{name:'People',exact:true}).click();
 await expect(button('Find 50 people')).toBeVisible();
 await capture('first-search');
 await page.setViewportSize({width:1440,height:980});
 await page.reload();
 await expect(button('Find another 50')).toBeVisible();
 const rows=page.locator('.net-row');
 await expect(rows).toHaveCount(50);
 await expect(rows.first()).toContainText('Ada Example');
 await capture('people');
 const summary=page.locator('.net-summary');
 for(const width of [768,900,960,640,540,390,1440]){
  await page.setViewportSize({width,height:900});
  const stats=await summary.locator('dl').boundingBox(),actions=await summary.locator('.net-actions').boundingBox();
  if(width===768)await capture('half-screen');
  if((await summary.boundingBox()).width>495){
   expect(Math.abs(stats.y+stats.height/2-actions.y-actions.height/2)).toBeLessThan(2);
   expect(actions.x).toBeGreaterThan(stats.x+stats.width);
  }else{
   expect(actions.y).toBeGreaterThan(stats.y+stats.height);
   expect(Math.abs(stats.width-actions.width)).toBeLessThan(2);
  }
  expect(await summary.evaluate(el=>el.scrollWidth<=el.clientWidth)).toBe(true);
 }
 const range=page.locator('.net-pages > span');
 await expect(range).toHaveText('1–50 of 52');
 expect((await range.boundingBox()).x).toBeLessThan((await button('Previous page').boundingBox()).x);
 expect((await button('Previous page').boundingBox()).x).toBeLessThan((await button('Next page').boundingBox()).x);
 await button('Next page').click();
 await expect(rows).toHaveCount(2);
 await button('Previous page').click();
 await expect(rows).toHaveCount(50);
 await button('Filters').click();
 await page.getByLabel('Affiliation').selectOption('Example University');
 await expect(rows).toHaveCount(26);
 await button('Reset').click();
 await button('Filters').click();
 await page.getByLabel('Search networking').fill('Ada Example');
 await expect(rows).toHaveCount(1);
 await page.getByLabel('Search networking').clear();
 await expect(rows).toHaveCount(50);
 await page.route('**/api/networking/fixture2',async route=>{
  await new Promise(resolve=>setTimeout(resolve,500));
  await route.continue().catch(()=>{});
 },{times:1});
 await rows.nth(2).click();
 await rows.first().click();
 const initial=page.getByLabel('Initial outreach draft');
 await expect(initial).toHaveValue(/Hi Ada/);
 const channel=page.getByLabel('Draft channel');
 await expect(channel.locator('option')).toHaveText(['Email','LinkedIn message']);
 await channel.selectOption('direct');
 await expect(initial).toHaveValue(/could we connect/);
 await expect(page.getByRole('link',{name:'Open email'})).toHaveCount(0);
 await channel.selectOption('email');
 await button('Regenerate drafts').click();
 await expect(initial).toHaveValue(/Revised invitation/);
 await page.route('**/api/networking/fixture0',async route=>{
  if(route.request().method()==='PATCH')return route.fulfill({status:503,json:{detail:'Save interrupted'}});
  await route.continue();
 },{times:1});
 await initial.fill('An invitation I edited.');
 await expect(page.getByText('Save interrupted')).toBeVisible();
 await button('Retry save').click();
 await expect(page.locator('.net-feedback')).toHaveText('Saved');
 await button('Copy message').click();
 await expect.poll(()=>page.evaluate(()=>navigator.clipboard.readText())).toBe('An invitation I edited.');
 await expect(page.getByRole('link',{name:'Open email'})).toHaveAttribute('href',/^mailto:contact0@example.org/);
 await button('Follow-up').click();
 await page.getByLabel('Follow-up draft').fill('An edited follow-up.');
 await button('Initial message').click();
 await page.locator('summary',{hasText:'Personal notes'}).click();
 await page.getByLabel('Personal notes').fill('Useful source');
 await button('Next person').click();
 await expect(initial).toHaveValue(/Hi Sam/);
 await expect(initial).toHaveAttribute('maxlength','200');
 await rows.first().click();
 await expect(initial).toHaveValue('An invitation I edited.');
 await page.locator('summary',{hasText:'Personal notes'}).click();
 await expect(page.getByLabel('Personal notes')).toHaveValue('Useful source');
 await page.locator('.net-profile').evaluate(el=>el.scrollTop=0);
 await capture('profile');
 const stage=page.getByLabel('Update conversation');
 const stages=['Ready','Contacted','Replied','Scheduled','Completed','Opportunity','Closed','Skipped'];
 await expect(stage.locator('option')).toHaveText(stages);
 await expect(page.getByLabel('Conversation filter').locator(':scope > option')).toHaveText(['Active people','All statuses',...stages]);
 await button('Mark contacted').click();
 await expect(initial).toHaveValue(/Hi Sam/);
 await expect(page.getByRole('progressbar',{name:'Weekly messages sent'})).toHaveCount(0);
 const metric=label=>page.locator('.net-summary dl div').filter({hasText:label}).locator('dd');
 await expect(metric('Contacted')).toHaveText('2');
 await button('Skip').click();
 await expect(initial).toHaveValue(/Hi Lee/);
 await expect(page.getByRole('button',{name:/Replenish skipped/})).toBeVisible();
 await rows.first().click();
 await expect(page.getByLabel('Follow-up draft')).toHaveValue('An edited follow-up.');
 await expect(button('Mark contacted')).toHaveCount(0);
 await page.getByLabel('Update conversation').selectOption('replied');
 await expect(page.getByLabel('Follow-up draft')).toHaveCount(0);
 await page.getByRole('link',{name:'Close profile'}).click();
 await button('1 due').click();
 await expect(rows).toHaveCount(1);
 await rows.first().click();
 await expect(rows.first()).toContainText('Contacted');
 await expect(rows.first()).toContainText('Follow-up due');
 await button('Mark follow-up sent').click();
 await expect(button('Mark follow-up sent')).toHaveCount(0);
 await expect(metric('Contacted')).toHaveText('2');
 await expect(metric('Replied')).toHaveText('1');
 await expect(metric('Conversations')).toHaveText('0');
 await page.getByLabel('Conversation filter').selectOption('ready');
 await expect(rows).toHaveCount(49);
 await button('Outreach results').click();
 await expect(page.getByRole('dialog')).toContainText('50% response rate');
 await button('Close').click();
 await page.setViewportSize({width:390,height:844});
 await capture('mobile-list');
 await rows.nth(18).scrollIntoViewIfNeeded();
 const position=await page.evaluate(()=>scrollY);
 await rows.nth(18).click();
 await expect(initial).toBeVisible();
 await page.keyboard.press('Escape');
 await expect(initial).toHaveCount(0);
 await expect.poll(()=>page.evaluate(()=>scrollY)).toBe(position);
 await rows.first().click();
 await expect(initial).toBeVisible();
 await capture('mobile-profile');
 await page.getByRole('link',{name:'Close profile'}).click();
 await button('Find another 50').click();
 await button('Pause').click();
 await expect(button('Resume')).toBeEnabled();
 await page.evaluate(()=>window.scrollTo(0,0));
 await capture('paused');
 await button('Resume').click();
 await expect(button('End search')).toHaveCount(0);
 await button('Pause').click();
 await button('End search').click();
 await expect(button('Find another 50')).toBeVisible();
 await page.getByRole('button',{name:/Replenish skipped/}).click();
 await expect(page.getByText('0 / 1 prepared',{exact:true})).toBeVisible();
 expect(await page.evaluate(()=>fetch('/api/state?scope=today').then(r=>r.json()).then(s=>s.preferences.paused))).toBe(true);
 await page.setViewportSize({width:1440,height:980});
 await page.getByLabel('Conversation filter').selectOption('skipped');
 await expect(rows).toHaveCount(1);
 await rows.first().click();
 await expect(stage).toHaveValue('skipped');
 await stage.selectOption('ready');
 await expect(initial).toHaveValue(/Hi Sam/);
 await page.reload();
 await expect(stage).toHaveValue('ready');
 await page.getByRole('tab',{name:'Job contacts',exact:true}).click();
 await page.getByRole('button',{name:/Riley Example/}).click();
 const jobStage=page.getByLabel('Conversation status',{exact:true});
 await expect(jobStage).toHaveValue('contacted');
 await expect(button('Mark follow-up sent')).toHaveCount(0);
 await jobStage.selectOption('scheduled');
 await expect(jobStage).toHaveValue('scheduled');
 await page.getByRole('link',{name:'Networking',exact:true}).click();
 await expect(stage).toHaveValue('scheduled');
 await stage.selectOption('completed');
 await expect(stage).toHaveValue('completed');
 await page.reload();
 await expect(stage).toHaveValue('completed');
 await page.locator('.net-history summary').click();
 await expect(page.locator('.net-history strong')).toHaveText(['Completed','Scheduled','Follow-up sent','Contacted']);
 expect(calls.filter(url=>/hunter|\/send|\/apply/.test(url))).toEqual([]);
 expect(errors).toEqual([]);
 console.log('Proactive networking passed',directory);
}finally{await browser?.close();server.kill()}

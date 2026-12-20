import json
from types import SimpleNamespace
from unittest.mock import AsyncMock
import pytest
from app.store import Store,now
from app import networking as n,workflow
from app.research import Research
from app.research_access import allowed_request,application_destination
from app.notify import Telegram

@pytest.fixture
def store(tmp_path):
 s=Store(tmp_path);s.set('networking_installed',True);s.set('preferences',{'paused':True,'telegram_enabled':True,'telegram_mode':'daily'});return s

def job(s):
 jid,_=s.upsert_job({'company':'Example','title':'AI Engineer','status':'matched','fit':'{}'})
 s.update_job(jid,fit={'decision':'match','score':90});return jid

def person():return {'name':'Ada Example','role':'AI team lead','company':'Example','url':'https://www.linkedin.com/in/ada-example','reason':'Current AI team lead','angle':'Discuss AI integration','sources':[{'url':'https://www.linkedin.com/in/ada-example','quote':'AI team lead','checked_at':now()}]}

def test_research_gate_is_durable_and_release_is_explicit(store):
 jid=job(store);assert not n.ensure(store,jid)
 assert not n.ensure(store,jid);assert len(store.rows('SELECT * FROM research_run'))==1
 run=store.one('SELECT * FROM research_run');n.complete(store,run,[person()])
 assert not n.ensure(store,jid)
 pid=store.one('SELECT id FROM person')['id'];store.execute("UPDATE person SET status='referral' WHERE id=?",(pid,))
 assert not n.ensure(store,jid)
 assert not n.ensure(Store(store.root),jid)
 n.release(store,jid);assert n.ensure(store,jid)
 assert store.get('preferences')['paused']
 assert store.one('SELECT state FROM networking_job')['state']=='released'

def test_no_contact_continues_but_blocked_does_not(store):
 jid=job(store);n.ensure(store,jid)
 store.execute("UPDATE networking_job SET state='blocked'")
 assert not n.ensure(store,jid)
 n.complete(store,store.one('SELECT * FROM research_run'),[])
 assert n.ensure(store,jid)

@pytest.mark.asyncio
@pytest.mark.parametrize('no_results',[False,True])
async def test_supplementary_lookup_preserves_existing_hold(store,no_results):
 jid=job(store);n.ensure(store,jid)
 store.execute("UPDATE networking_job SET state='held'")
 async def call(action,**kwargs):
  if action=='check':return {'mode':'research','connections':[{'site':'linkedin','state':'connected','reason':''}]}
  return {'url':kwargs['url'],'text':'No results' if no_results else 'Unavailable','links':[]}
 research=Research(store,None,Telegram(store),SimpleNamespace(call=call))
 await research.perform(store.one('SELECT * FROM research_run'))
 assert store.one('SELECT state FROM research_run')['state']==('done' if no_results else 'failed')
 assert store.one('SELECT state FROM networking_job')['state']=='held'
 assert not store.one("SELECT 1 FROM run WHERE kind='apply'")


def test_profile_dedup_preserves_job_links(store):
 jid=job(store);p,new=n.add_person(store,person(),job_id=jid)
 same,new=n.add_person(store,person(),job_id=jid)
 assert same==p and not new
 assert not n.people(store,'history')
 assert not n.people(store,'jobs')  # A link alone is not a qualifying hold.
 assert n.people(store)[0]['jobs'][0]['id']==jid

def test_releasing_while_research_in_flight_cannot_restore_hold(store):
 jid=job(store);n.ensure(store,jid);run=store.one('SELECT * FROM research_run')
 n.release(store,jid);assert n.complete(store,run,[person()])==0
 assert n.ensure(store,jid)

def test_no_retroactive_research_of_submitted_or_uncertain_jobs(store):
 jid=job(store);store.update_job(jid,status='uncertain',submission_state='pending')
 assert not n.ensure(store,jid);assert not store.rows('SELECT * FROM research_run')

@pytest.mark.parametrize('url,method,resource',[
 ('https://www.linkedin.com/voyager/api/messaging','POST','fetch'),
 ('https://www.linkedin.com/in/x','POST','document'),
 ('https://www.linkedin.com/messaging/thread/x','GET','document'),
 ('https://www.linkedin.com/jobs/view/1?apply=true','GET','document'),
 ('https://www.indeed.com/apply','GET','document'),
 ('https://www.indeed.com/savejob','GET','fetch'),
 ('https://www.linkedin.com/voyager/api/unknown','GET','fetch'),
 ('https://www.linkedin.com/feed','GET','websocket'),
 ('https://www.indeed.com/account/settings','GET','document'),
])
def test_research_rejects_account_actions(url,method,resource):assert not allowed_request(url,method,resource)

@pytest.mark.parametrize('url',['https://www.linkedin.com/in/ada','https://www.linkedin.com/search/results/people/?keywords=AI','https://www.linkedin.com/jobs/view/123','https://www.indeed.com/jobs?q=AI','https://www.indeed.com/viewjob?jk=123','https://example.org/team/ada'])
def test_read_destinations(url):assert allowed_request(url)

@pytest.mark.parametrize('url',['https://linkedin.com/jobs/view/1','https://www.linkedin.com/jobs/apply/1','https://secure.indeed.com/apply','https://www.indeed.co.uk/viewjob?jk=1','https://indeed.co.uk/viewjob?jk=1','https://ca.indeed.com/viewjob?jk=1'])
def test_application_browser_rejects_job_boards(url):
 with pytest.raises(ValueError):application_destination(url)

def test_application_browser_allows_external_ats():application_destination('https://jobs.ashbyhq.com/example/123')

@pytest.mark.asyncio
async def test_global_check_deduplicates_and_does_not_release_holds(store):
 jid=job(store);n.ensure(store,jid);n.complete(store,store.one('SELECT * FROM research_run'),[person()])
 fake=SimpleNamespace(call=AsyncMock(return_value={'mode':'research','connections':[{'site':'linkedin','state':'sign_in_needed','reason':'Sign in'},{'site':'indeed','state':'connected','reason':''}]}))
 research=Research(store,None,Telegram(store),fake)
 await research.check(True);await research.check(True)
 deliveries=store.rows('SELECT * FROM delivery');assert len(deliveries)==1
 assert 'reply_markup' not in json.loads(deliveries[0]['payload'])
 fake.call.return_value={'mode':'research','connections':[{'site':'linkedin','state':'connected','reason':''},{'site':'indeed','state':'connected','reason':''}]}
 await research.check(True)
 assert not n.ensure(store,jid) and store.get('preferences')['paused']
 assert store.one('SELECT state FROM delivery')['state']=='suppressed'

@pytest.mark.asyncio
async def test_login_alert_delivers_even_in_daily_mode(store):
 store.secret('telegram_token','fixture');store.set('telegram_chat',42)
 telegram=Telegram(store);telegram.request=AsyncMock(return_value=[])
 telegram.queue_research('research-auth:linkedin:incident','Sign in')
 await telegram.tick()
 assert any(c.args[0]=='sendMessage' and c.args[1]['text']=='Sign in' for c in telegram.request.call_args_list)


def test_retired_standalone_runs_are_cancelled_and_settings_removed(store):
 from app.store import uid
 store.set('networking_settings',{'general_paused':False,'runs_per_day':10,'job_people':3})
 stamp=now()
 store.execute("INSERT INTO research_run(id,run_key,state,available_at,created_at,updated_at) VALUES(?,?,'queued',?,?,?)",(uid(),'general:old',stamp,stamp,stamp))
 reopened=Store(store.root)
 assert reopened.one('SELECT state FROM research_run')['state']=='cancelled'
 assert reopened.get('networking_settings')['job_people']==3
 assert 'general_paused' not in reopened.get('networking_settings')
 assert reopened.get('preferences')['paused']
 assert not n.snapshot(reopened)['runs']
 with pytest.raises(ValueError):Research(reopened,None,None).enqueue('general:new')


def test_networking_groups_visible_without_changing_submission_history(store):
 jid=job(store);n.ensure(store,jid)
 group=store.one(f'SELECT {workflow.GROUP_SQL} g FROM job j WHERE j.id=?',(jid,))['g'];assert group=='finding_contacts'
 n.complete(store,store.one('SELECT * FROM research_run'),[person()])
 group=store.one(f'SELECT {workflow.GROUP_SQL} g FROM job j WHERE j.id=?',(jid,))['g'];assert group=='networking_hold'
 store.update_job(jid,status='applied',submission_state='confirmed')
 assert store.one(f'SELECT {workflow.GROUP_SQL} g FROM job j WHERE j.id=?',(jid,))['g']=='applied'
 store.update_job(jid,status='uncertain',submission_state='pending')
 assert store.one(f'SELECT {workflow.GROUP_SQL} g FROM job j WHERE j.id=?',(jid,))['g']=='unconfirmed'
 store.update_job(jid,status='review',submission_state='none')
 assert store.one(f'SELECT {workflow.GROUP_SQL} g FROM job j WHERE j.id=?',(jid,))['g']=='review'

@pytest.mark.asyncio
async def test_changed_role_during_research_cannot_receive_old_results(store):
 jid=job(store);n.ensure(store,jid);run=store.one('SELECT * FROM research_run');run['fingerprint']=n.fingerprint(store.job(jid))
 store.update_job(jid,title='Different Engineer');n.ensure(store,jid)
 assert n.complete(store,run,[person()])==0
 assert store.one('SELECT state FROM networking_job')['state']=='pending'

def test_reminder_dismissal_is_permanent_for_that_hold(store):
 jid=job(store);n.ensure(store,jid);n.complete(store,store.one('SELECT * FROM research_run'),[person()])
 store.execute('UPDATE networking_job SET held_at=?',(now()-8*86400,))
 research=Research(store,None,Telegram(store));research.schedule()
 reminder=store.one("SELECT * FROM task WHERE dedup_key LIKE 'networking-reminder:%'")
 assert reminder
 store.execute("UPDATE task SET state='done' WHERE id=?",(reminder['id'],))
 research.schedule()
 assert len(store.rows("SELECT * FROM task WHERE dedup_key LIKE 'networking-reminder:%'"))==1

def test_manual_contact_stops_queued_research_and_surfaces_a_task(store):
 jid=job(store);n.ensure(store,jid);n.add_person(store,person(),job_id=jid)
 n.hold_for_contact(store,jid)
 assert store.one('SELECT state FROM networking_job')['state']=='held'
 assert store.one('SELECT state FROM research_run')['state']=='cancelled'
 assert store.one("SELECT state FROM task WHERE kind='networking'")['state']=='open'
 n.release(store,jid);n.hold_for_contact(store,jid)
 assert n.ensure(store,jid)

def test_explicit_retry_replaces_old_waiting_search(store):
 jid=job(store);n.ensure(store,jid)
 store.execute("UPDATE research_run SET state='waiting'")
 n.retry(store,jid);n.retry(store,jid)
 assert len(store.rows("SELECT id FROM research_run WHERE state='queued'"))==1

@pytest.mark.asyncio
@pytest.mark.parametrize('invalid',[False,True])
async def test_research_requires_observed_profile_evidence_before_holding_job(store,invalid):
 jid=job(store);n.ensure(store,jid);run=store.one('SELECT * FROM research_run')
 contact=person();url=contact['url'];quote='Ada Example leads the AI team at Example.'
 async def call(action,**kwargs):
  if action=='check':return {'mode':'research','connections':[{'site':'linkedin','state':'connected','reason':''}]}
  u=kwargs['url']
  if u==url:return {'url':url,'text':quote,'links':[],'title':'Ada'}
  return {'url':u,'text':'Search results','links':[{'url':url,'label':'Ada Example'}]}
 contact['quote']='Invented evidence' if invalid else quote
 ai=SimpleNamespace(decide=AsyncMock(return_value={'contacts':[contact]}))
 research=Research(store,ai,Telegram(store),SimpleNamespace(call=call))
 await research.perform(run)
 assert store.one('SELECT state FROM networking_job')['state']==('blocked' if invalid else 'held')
 assert store.one('SELECT state FROM research_run')['state']==('failed' if invalid else 'done')
 assert len(n.people(store))==(0 if invalid else 1)
 assert not n.ensure(store,jid)

@pytest.mark.parametrize('url',['https://www.linkedin.com/jobs/view/1?%61pply=true','https://www.linkedin.com/jobs/view/1?%2561pply=true'])
def test_encoded_account_action_is_blocked(url):assert not allowed_request(url)

@pytest.mark.asyncio
async def test_saved_contact_is_rechecked_before_reuse(store,monkeypatch):
 from app import contact_email
 jid=job(store);n.ensure(store,jid);run=store.one('SELECT * FROM research_run')
 contact=person();pid,_=n.add_person(store,contact,job_id=jid)
 contact_email.save(store,pid,None,'opt_out')
 email_lookup=AsyncMock(return_value=None)
 monkeypatch.setattr(contact_email,'lookup',email_lookup)
 store.execute("UPDATE person SET notes='Keep my conversation note' WHERE id=?",(pid,))
 quote='Ada Example leads the AI team at Example.';reads=[]
 async def call(action,**kwargs):
  if action=='check':return {'mode':'research','connections':[{'site':'linkedin','state':'connected','reason':''}]}
  u=kwargs['url'];reads.append(u)
  return {'url':u,'text':quote if u==contact['url'] else 'No results','links':[]}
 contact['quote']=quote
 ai=SimpleNamespace(decide=AsyncMock(return_value={'contacts':[contact]}))
 await Research(store,ai,Telegram(store),SimpleNamespace(call=call)).perform(run)
 assert contact['url'] in reads
 email_lookup.assert_not_awaited()
 assert store.one('SELECT state FROM networking_job')['state']=='held'
 assert store.one('SELECT count(*) n FROM person')['n']==1
 assert store.one('SELECT notes FROM person')['notes']=='Keep my conversation note'
 assert store.one('SELECT person_id FROM job_person WHERE job_id=?',(jid,))['person_id']==pid

@pytest.mark.asyncio
async def test_guard_blocks_real_write_requests_and_sockets(tmp_path,monkeypatch):
 import os,threading
 from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
 from app import research_access as access
 writes=[]
 class Handler(BaseHTTPRequestHandler):
  def log_message(self,*args):pass
  def do_GET(self):
   self.send_response(200);self.send_header('Content-Type','text/html');self.end_headers()
   self.wfile.write(b'<h1>Read-only fixture</h1><button onclick="fetch(\'/message\',{method:\'POST\',body:\'forbidden\'}).catch(()=>{})">Send</button><iframe src="/frame"></iframe>')
  def do_POST(self):writes.append(self.path);self.send_response(200);self.end_headers()
 server=ThreadingHTTPServer(('127.0.0.1',0),Handler);thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
 async def fixture_url(url):pass
 monkeypatch.setattr(access,'public_url',fixture_url)
 browser=access.GuardedBrowser(tmp_path/'browser',dict(os.environ),headless=True)
 try:
  await browser.start()
  page=await browser.context.new_page()
  await page.goto(f'http://127.0.0.1:{server.server_port}/in/fixture',wait_until='domcontentloaded')
  await page.get_by_role('button',name='Send',exact=True).click()
  await page.evaluate("fetch('/arbitrary', {method:'POST',body:'forbidden'}).catch(()=>{})")
  await page.wait_for_timeout(150)
  assert writes==[]
 finally:
  await browser.close();server.shutdown();server.server_close()

@pytest.mark.asyncio
async def test_ranked_contacts_ignore_legacy_call_caps_and_keep_person_limits(store):
 store.set('networking_settings',{'job_calls':1,'job_people':3})
 assert 'job_calls' not in n.settings(store).model_dump()
 jid=job(store)
 research=Research(store,None,Telegram(store))
 n.ensure(store,jid)
 run=store.one('SELECT * FROM research_run')
 store.execute('UPDATE research_run SET calls=999 WHERE id=?',(run['id'],))
 contacts=[{'name':f'Person {i}','role':'AI Engineer','company':'Example','url':f'https://www.linkedin.com/in/person-{i}','reason':'Relevant team work','angle':'Discuss AI','quote':f'Person {i} works on AI at Example.','priority':priority} for i,priority in enumerate([5,4,3,2,1,1])]
 async def call(action,**kwargs):
  if action=='check':return {'mode':'research','connections':[{'site':'linkedin','state':'connected','reason':''}]}
  u=kwargs['url'];contact=next((c for c in contacts if c['url']==u),None)
  if contact:return {'url':u,'text':contact['quote'],'links':[]}
  return {'url':u,'text':'Search results','links':[{'url':c['url'],'label':c['name']} for c in contacts]}
 research.client=SimpleNamespace(call=call)
 research.ai=SimpleNamespace(decide=AsyncMock(return_value={'contacts':contacts+[contacts[0]]}))
 await research.perform(run)
 result=store.one('SELECT * FROM research_run')
 assert result['state']=='done' and result['calls']==1000
 rows=n.people(store,job_id=jid)
 assert len(rows)==3
 assert [p['priority'] for p in rows]==[2,2,2]
 assert 'Person 0' not in [p['name'] for p in rows]
 assert result['pages']==15  # Three searches, six profiles and six email reads.


def test_job_priority_does_not_overwrite_another_job(store):
 first=job(store);second,_=store.upsert_job({'company':'Other','title':'AI Engineer','status':'matched'})
 store.update_job(second,fit={'decision':'match','score':90})
 p=person();p['priority']=2
 assert n.complete(store,{'job_id':None},[p])==0
 for jid,priority in [(first,1),(second,4)]:
  n.ensure(store,jid);n.complete(store,store.one('SELECT * FROM research_run WHERE job_id=?',(jid,)),[{**p,'priority':priority}])
 assert n.people(store,job_id=first)[0]['priority']==1
 assert n.people(store,job_id=second)[0]['priority']==4

@pytest.mark.asyncio
async def test_hiring_manager_searches_first_and_evidence_controls_top_priority(store):
 from urllib.parse import unquote
 jid=job(store);n.ensure(store,jid);run=store.one('SELECT * FROM research_run')
 store.set('networking_settings',{'job_people':3,'alumni_school':'Example University'})
 candidates=[
  {'name':'Engineer Example','role':'Engineer','company':'Example','url':'https://example.org/engineer','quote':'Engineer Example builds AI at Example.','priority':1,'hiring_manager_evidence':''},
  {'name':'Manager Example','role':'Engineering Manager','company':'Example','url':'https://example.org/manager','quote':'Manager Example is the hiring manager for the AI Engineer opening at Example.','priority':5,'hiring_manager_evidence':'Manager Example is the hiring manager for the AI Engineer opening at Example.'},
  {'name':'Lead Example','role':'Team Lead','company':'Example','url':'https://example.org/lead','quote':'Lead Example leads AI at Example.','priority':1,'hiring_manager_evidence':'Invented hiring manager quote'},
 ]
 candidates.append({'name':'Alum Example','role':'Developer','company':'Example','url':'https://example.org/alum','quote':'Alum Example builds AI at Example. Education: Example University.','priority':5,'school_evidence':'Education: Example University.'})
 candidates[0]['school_evidence']='Education: Example University.'
 for c in candidates:c.update(reason='Relevant AI work',angle='Discuss this role')
 reads=[]
 async def call(action,**kwargs):
  if action=='check':return {'mode':'research','connections':[]}
  u=kwargs['url'];reads.append(unquote(u))
  c=next((c for c in candidates if c['url']==u),None)
  return {'url':u,'text':c['quote'] if c else 'Search results','links':[] if c else [{'url':c['url'],'label':c['name']} for c in (candidates[3:] if 'Example University' in reads[-1] else candidates[:3])]}
 ai=SimpleNamespace(decide=AsyncMock(return_value={'contacts':candidates}))
 await Research(store,ai,None,SimpleNamespace(call=call)).perform(run)
 assert 'hiring manager' in reads[0] and 'Example University' in reads[1]
 people=n.people(store,job_id=jid)
 assert people[0]['name']=='Manager Example' and people[0]['priority']==1
 assert all(p['priority']>=2 for p in people[1:])
 assert next(p for p in people if p['name']=='Alum Example')['priority']==2
 assert not next(p for p in people if p['name']=='Engineer Example')['sources'][0]['school_evidence']
 assert store.one('SELECT state FROM research_run')['state']=='done'

@pytest.mark.asyncio
async def test_job_discovery_includes_city_exceptions_without_general_people_search(store):
 store.set('profile',{'nonremote_locations':['Boston, MA','Washington, DC']})
 urls=[]
 async def read(url):urls.append(url);return {'url':url,'links':[]}
 await Research(store,None,None).discover(read,{'linkedin','indeed'})
 from urllib.parse import unquote
 assert len(urls)==6
 assert all(any(city in unquote(u) for u in urls) for city in ['Boston, MA','Washington, DC'])
 assert all('/people/' not in u for u in urls)

def test_access_restriction_is_not_a_signout(store):
 research=Research(store,None,Telegram(store))
 research.record_check({'mode':'research','connections':[{'site':'indeed','state':'verification_needed','reason':'Access restricted'}]})
 assert not store.one('SELECT payload FROM delivery')
 assert store.one('SELECT state FROM research_connection')['state']=='verification_needed'

@pytest.mark.asyncio
@pytest.mark.parametrize('text,menu,expected',[
 ('My Jobs',False,'unavailable'),('Hello, there',False,'unavailable'),
 ('Sign in\nMy Jobs',False,'sign_in_needed'),('My Jobs',True,'connected'),
 ('Hello, Example\nMy Jobs',False,'connected'),('Sign out',False,'connected'),
 ('Sign in\nSign out',True,'unavailable')])
async def test_indeed_login_evidence(tmp_path,text,menu,expected):
 from app.research_access import GuardedBrowser,SITES
 browser=GuardedBrowser(tmp_path,{})
 browser.read=AsyncMock(return_value={'url':SITES['indeed'],'status':200,'text':text,'job_data':{'account_menu':menu}})
 assert (await browser.check('indeed'))['state']==expected

@pytest.mark.parametrize('code,text,expected',[
 (401,'','sign_in_needed'),(403,'','access_denied'),(429,'','rate_limited'),
 (403,'Verify you are human','verification_needed'),(503,'','unavailable'),
 (200,'Unusual activity detected','verification_needed')])
def test_browser_distinguishes_access_errors(code,text,expected):
 from app.research_access import access_error,connection_state
 assert connection_state(access_error(code,text))==expected
 assert not access_error(200,'Jobs\nExperience with CAPTCHA, fraud prevention and security verification')


@pytest.mark.asyncio
async def test_reuse_fresh_research_results_without_advancing_time(store):
 client=SimpleNamespace(call=AsyncMock())
 research=Research(store,None,Telegram(store),client)
 result={'mode':'research','connections':[{'site':site,'state':'connected','reason':''} for site in ('indeed','linkedin')]}
 research.record_check(result)
 before=store.get('research_checked_at')
 assert len(await research.connection_snapshot())==2
 client.call.assert_not_called()
 assert store.get('research_checked_at')==before
 store.execute('UPDATE research_connection SET last_checked=0')
 client.call.return_value=result
 await research.connection_snapshot()
 client.call.assert_awaited_once()


@pytest.mark.asyncio
async def test_restricted_board_does_not_stop_other_board(store):
 from app.research_access import ResearchUnavailable
 research=Research(store,None,Telegram(store))
 store.set('profile',{'nonremote_locations':['Boston, MA','Washington, DC']})
 research.record_check({'mode':'research','connections':[{'site':site,'state':'connected','reason':''} for site in ('indeed','linkedin')]})
 seen=[]
 async def read(url):
  seen.append(url)
  if 'linkedin.com' in url:raise ResearchUnavailable('Rate limited (HTTP 429)')
  return {'links':[]}
 with pytest.raises(ResearchUnavailable,match='linkedin: Rate limited'):
  await research.discover(read,{'indeed','linkedin'})
 assert sum('linkedin.com' in url for url in seen)==1
 assert sum('indeed.com' in url for url in seen)==3
 assert store.one("SELECT state FROM research_connection WHERE site='linkedin'")['state']=='rate_limited'
 assert store.one("SELECT state FROM research_connection WHERE site='indeed'")['state']=='connected'


@pytest.mark.asyncio
async def test_cooldown_prevents_repeat_requests_for_same_site(tmp_path,monkeypatch):
 from app import research_access as access
 browser=access.GuardedBrowser(tmp_path,{})
 from unittest.mock import Mock
 page=Mock(goto=AsyncMock(return_value=SimpleNamespace(status=429,headers={'retry-after':'1800'})),
     wait_for_timeout=AsyncMock(),locator=lambda _:SimpleNamespace(inner_text=AsyncMock(return_value='')),close=AsyncMock())
 browser.context=SimpleNamespace(new_page=AsyncMock(return_value=page))
 browser.auth_blocked={}
 monkeypatch.setattr(access,'public_url',AsyncMock())
 for _ in range(2):
  assert (await browser.check('indeed'))['state']=='rate_limited'
 page.goto.assert_awaited_once()
 assert (await browser.check('linkedin'))['state']=='rate_limited'
 assert page.goto.await_count==2

@pytest.mark.asyncio
@pytest.mark.parametrize('pages,expected',[
    (['Loading…'],'unavailable'),
    (['Sign in\nPassword','My network\nMessaging'],'connected'),
    (['Sign in\nPassword']*2,'sign_in_needed'),
])
async def test_only_verified_login_prompts_request_reconnection(tmp_path,pages,expected):
 from app.research_access import GuardedBrowser,SITES
 browser=GuardedBrowser(tmp_path,{})
 browser.read=AsyncMock(side_effect=[{'url':SITES['linkedin'],'status':200,'text':text} for text in pages])
 assert (await browser.verified_check('linkedin'))['state']==expected
 assert browser.read.await_count==len(pages)


@pytest.mark.asyncio
async def test_background_connection_refresh_never_resumes_a_paused_session(store):
 result={'mode':'research','connections':[{'site':'indeed','state':'connected','reason':''}]}
 client=SimpleNamespace(call=AsyncMock(return_value=result))
 monitor=Research(store,None,Telegram(store),client)
 store.set('research_browser_mode','manual')
 await monitor.check(monitor=True)
 client.call.assert_not_called()
 store.set('research_browser_mode','research')
 rid=store.enqueue('import',payload={'url':'https://www.indeed.com/viewjob?jk=1234567890123456'})
 store.finish(rid,'waiting','Research access: Authentication required')
 await monitor.check(monitor=True)
 await monitor.check(monitor=True)
 client.call.assert_awaited_once_with('check',resume=False)
 assert store.one('SELECT state FROM research_connection')['state']=='connected'
 assert store.one('SELECT state FROM run WHERE id=?',(rid,))['state']=='waiting'
 assert store.get('preferences')['paused']

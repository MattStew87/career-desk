import base64,gzip,json
from types import SimpleNamespace
from unittest.mock import AsyncMock,Mock
import httpx,pytest
from app.store import Store,now,dump
from app import discovery
from app.job_links import posting_url
from app.job_import import import_posting,browser_posting
from app.research_access import ResearchUnavailable
from app.research import Research
from app.notify import Telegram

URL='https://www.indeed.com/viewjob?jk=0123456789abcdef'

def wrapper(target):
 return 'https://cts.indeed.com/v3/'+base64.urlsafe_b64encode(gzip.compress(json.dumps({'u':target,'m':'fixture'}).encode())).decode().rstrip('=')+'/signature'

def page(url=URL):
 return {'url':url,'title':'Engineer - Indeed','text':'Job description '+('Build database services. '*12),'status':200,'links':[], 'job_data':{'title':'Engineer','company':'Example','description':'Build database services. '*12,'location':'Remote US','buttons':['Apply on Indeed'],'json_ld':[]}}

@pytest.fixture
def store(tmp_path):
 s=Store(tmp_path);s.set('research_browser_mode','research');s.set('preferences',{'paused':True});return s


def test_indeed_wrapper_and_tracking_variants_have_one_identity():
 tracked=wrapper('https://www.indeed.com/rc/clk?jk=0123456789abcdef&from=email')
 assert posting_url(tracked)==URL
 assert discovery.job_key(tracked)==discovery.job_key(URL)=='indeed:0123456789abcdef'
 assert discovery.job_key('https://www.linkedin.com/comm/jobs/view/12345?tracking=x')=='linkedin:12345'
 assert discovery.job_key('https://jobs.lever.co/example/abc/apply')=='lever:abc'

@pytest.mark.parametrize('target',[
 'https://127.0.0.1/admin',
 'https://evil.example/viewjob?jk=0123456789abcdef',
 'https://www.indeed.com/unsubscribe',
 'https://www.indeed.com/rc/clk?jk=bad',
 'https://www.indeed.com/pagead/clk',
 'https://www.indeed.com/pagead/clk?ad=short',
 'https://www.indeed.com/unsubscribe?ad='+'a'*30,
 'https://www.indeed.com/settings?jk=0123456789abcdef',
 'https://www.indeed.com/pagead/clk?ad='+'a'*19,
])
def test_wrapper_cannot_be_used_as_arbitrary_navigation(target):
 with pytest.raises(ValueError):posting_url(wrapper(target))


def test_wrapper_decompression_is_bounded():
 with pytest.raises(ValueError):posting_url(wrapper('x'*100000))

@pytest.mark.asyncio
async def test_signed_in_import_keeps_quick_apply_posting_and_source(store):
 tracked=wrapper('https://www.indeed.com/rc/clk?jk=0123456789abcdef')
 store.execute('INSERT INTO message VALUES(?,?,?,?,?,?,?,?,?,?)',('alert','thread','Indeed','Jobs','View job: '+tracked,now(),None,'job_alert','{}',1))
 client=SimpleNamespace(call=AsyncMock(return_value=page()))
 research=SimpleNamespace(client=client)
 jid=await import_posting(store,research,{'url':tracked,'message_id':'alert'})
 again=await import_posting(store,research,{'url':URL})
 assert again==jid and len(store.rows('SELECT * FROM job'))==1
 assert client.call.await_count==1
 assert store.job(jid)['description'].startswith('Build database services')
 assert len(store.rows("SELECT * FROM run WHERE kind='evaluate'"))==1
 event=store.one("SELECT details FROM event WHERE kind='job_alert_import' AND json_extract(details,'$.message_id')='alert'")
 assert json.loads(event['details'])['application_method']=='quick_apply'
 assert store.job(jid)['submission_state']=='none'

@pytest.mark.asyncio
async def test_already_applied_legacy_url_is_not_imported_or_submitted_again(store):
 jid,_=store.upsert_job({'url':URL,'title':'Engineer','company':'Example','status':'applied','submission_state':'confirmed_manual'})
 research=SimpleNamespace(client=SimpleNamespace(call=AsyncMock()))
 result=await import_posting(store,research,{'url':wrapper('https://www.indeed.com/rc/clk?jk=0123456789abcdef')})
 assert result==jid and store.job(jid)['status']=='applied'
 research.client.call.assert_not_called();assert not store.rows('SELECT * FROM run')

@pytest.mark.asyncio
async def test_http_failure_uses_browser_fallback(store,monkeypatch):
 url='https://example.com/jobs/engineer';mock=AsyncMock(side_effect=httpx.ConnectError('blocked'))
 monkeypatch.setattr(discovery,'import_url',mock)
 client=SimpleNamespace(call=AsyncMock(return_value=page(url)))
 jid=await import_posting(store,SimpleNamespace(client=client),{'url':url})
 assert store.job(jid)['company']=='Example';client.call.assert_awaited_once_with('read',url=url)

@pytest.mark.asyncio
async def test_external_apply_link_must_match_employer_and_role(store,monkeypatch):
 p=page();p['links']=[{'url':'https://example.com/jobs/engineer','label':'Apply on company site'}]
 monkeypatch.setattr(discovery,'import_url',AsyncMock(return_value={'url':'https://example.com/jobs/engineer','apply_url':'https://example.com/jobs/engineer','title':'Engineer','company':'Example','description':'Description'}))
 jid=await import_posting(store,SimpleNamespace(client=SimpleNamespace(call=AsyncMock(return_value=p))),{'url':URL})
 assert store.job(jid)['apply_url']=='https://example.com/jobs/engineer'
 event=store.one("SELECT details FROM event WHERE kind='job_alert_import'")
 assert json.loads(event['details'])['application_method']=='employer_site'

@pytest.mark.asyncio
async def test_verification_or_manual_mode_does_not_create_fake_job(store):
 research=SimpleNamespace(client=SimpleNamespace(call=AsyncMock(side_effect=ResearchUnavailable('Verification needed'))))
 with pytest.raises(ResearchUnavailable):await import_posting(store,research,{'url':URL})
 assert not store.rows('SELECT * FROM job')
 store.set('research_browser_mode','manual');research.client.call.reset_mock()
 with pytest.raises(ResearchUnavailable):await import_posting(store,research,{'url':URL})
 research.client.call.assert_not_called()


def test_browser_does_not_import_a_login_page_as_a_job():
 p=page();p['job_data']={'title':'Sign in','company':'','json_ld':[]}
 with pytest.raises(ResearchUnavailable):browser_posting(p)

@pytest.mark.asyncio
async def test_global_sign_in_check_requeues_waiting_alert_without_unpausing(store):
 rid=store.enqueue('import',payload={'url':URL});store.finish(rid,'waiting','Research access: Sign-in needed')
 tid=store.task('worker','Job alert needs browser access','Sign-in',key='run:'+rid)
 client=SimpleNamespace(call=AsyncMock(return_value={'mode':'research','connections':[{'site':'indeed','state':'connected','reason':''}]}))
 await Research(store,None,Telegram(store),client).check(True)
 assert store.one('SELECT state FROM run WHERE id=?',(rid,))['state']=='queued'
 assert store.one('SELECT state FROM task WHERE id=?',(tid,))['state']=='done'
 assert store.get('preferences')['paused']


def test_generic_apply_button_does_not_prove_quick_apply():
 p=page();p['job_data']['buttons']=['Apply now']
 assert browser_posting(p)[1]=='unknown'

@pytest.mark.asyncio
async def test_direct_search_imports_native_postings_outside_email(store):
 linkedin='https://www.linkedin.com/jobs/view/12345'
 async def read(url):
  if '/jobs/search/' in url:return {'links':[{'url':linkedin,'label':'Engineer'}]}
  if '/jobs?' in url:return {'links':[{'url':URL.replace('/viewjob?','/rc/clk?')+'&from=search','label':'Engineer'},{'url':URL,'label':'Duplicate card'}]}
  return page(url)
 research=Research(store,None,Telegram(store),SimpleNamespace(call=AsyncMock()))
 await research.discover(read,['linkedin','indeed'])
 jobs=store.rows('SELECT * FROM job')
 assert len(jobs)==2 and all(j['source']=='research' and j['status']=='discovered' for j in jobs)
 assert len(store.rows("SELECT * FROM run WHERE kind='evaluate'"))==2
 assert not store.rows("SELECT * FROM run WHERE kind='apply'")
 research.client.call.assert_not_called()  # Uses the bounded discovery reader.

@pytest.mark.asyncio
async def test_global_sign_in_resumes_only_matching_unsent_board_applications(store):
 jid,_=store.upsert_job({'url':URL,'apply_url':URL,'title':'Engineer','company':'Example','status':'needs_you'})
 rid=store.enqueue('apply',jid);store.finish(rid,'waiting','Research access: sign in')
 research=Research(store,None,Telegram(store))
 research.record_check({'mode':'research','connections':[{'site':'linkedin','state':'connected','reason':''}]},True)
 assert store.one('SELECT state FROM run WHERE id=?',(rid,))['state']=='waiting'
 research.record_check({'mode':'research','connections':[{'site':'indeed','state':'connected','reason':''}]},True)
 assert store.one('SELECT state FROM run WHERE id=?',(rid,))['state']=='queued'
 assert store.get('preferences')['paused'] is True
 store.finish(rid,'waiting','Research access: sign in');store.update_job(jid,submission_state='pending',status='uncertain')
 research.record_check({'mode':'research','connections':[{'site':'indeed','state':'connected','reason':''}]},True)
 assert store.one('SELECT state FROM run WHERE id=?',(rid,))['state']=='waiting'

@pytest.mark.parametrize('reason,attempts',[
 ('The job page did not expose a reliable title, employer and full description',1),
 ('This destination is not permitted for research',1),('The job page returned HTTP 404',1),
 ('Sign-in needed',3)])
def test_reconnect_does_not_requeue_invalid_or_exhausted_imports(store,reason,attempts):
 rid=store.enqueue('import',payload={'url':URL})
 store.finish(rid,'waiting','Research access: '+reason)
 store.execute('UPDATE run SET attempts=? WHERE id=?',(attempts,rid))
 Research(store,None,Telegram(store)).record_check({'mode':'research','connections':[{'site':'indeed','state':'connected','reason':''}]},True)
 assert store.one('SELECT state FROM run WHERE id=?',(rid,))['state']=='waiting'


def test_only_recovery_of_relevant_board_restarts_import(store):
 rid=store.enqueue('import',payload={'url':wrapper(URL)})
 store.finish(rid,'waiting','Research access: Sign-in needed')
 research=Research(store,None,Telegram(store))
 linked={'site':'linkedin','state':'connected','reason':''}
 indeed={'site':'indeed','state':'connected','reason':''}
 research.record_check({'mode':'research','connections':[linked]},True)
 assert store.one('SELECT state FROM run WHERE id=?',(rid,))['state']=='waiting'
 research.record_check({'mode':'research','connections':[linked,indeed]})
 assert store.one('SELECT state FROM run WHERE id=?',(rid,))['state']=='queued'

@pytest.mark.asyncio
async def test_unreadable_posting_does_not_invalidate_login(store,monkeypatch):
 import asyncio
 from app.worker import Worker
 worker=Worker(store,None,None,None,Telegram(store))
 store.set('research_checked_at',123)
 rid=store.enqueue('import',payload={'url':URL})
 worker.perform=AsyncMock(side_effect=ResearchUnavailable('The job page did not expose a reliable title, employer and full description'))
 monkeypatch.setattr(store,'claim',Mock(side_effect=[store.claim(('import',)),asyncio.CancelledError()]))
 with pytest.raises(asyncio.CancelledError):await worker.loop(('import',))
 assert store.one('select state from run where id=?',(rid,))['state']=='failed'
 assert store.get('research_checked_at')==123
 assert not store.one("select id from task where dedup_key=?",('run:'+rid,))

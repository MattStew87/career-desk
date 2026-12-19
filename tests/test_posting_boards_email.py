import json
from unittest.mock import AsyncMock
import httpx
import pytest
from test_core import store,client
from app import posting_health as ph,company_boards as cb,contact_email as ce,company_policy
from app.store import now,dump

@pytest.mark.asyncio
@pytest.mark.parametrize('status,submission',[('applying','none'),('uncertain','pending'),('applied','confirmed'),('rejected','manual')])
async def test_posting_check_preserves_application_lifecycle(store,monkeypatch,status,submission):
 j,_=store.upsert_job({'company':'Example','title':'Engineer','status':status,'submission_state':submission})
 probe=AsyncMock(return_value=('closed','Closed',['https://example.org/job']))
 monkeypatch.setattr(ph,'probe',probe)
 await ph.check(store,j)
 assert store.job(j)['status']==status
 probe.assert_not_called()

@pytest.mark.asyncio
async def test_posting_result_cannot_overwrite_new_submission(store,monkeypatch):
 j,_=store.upsert_job({'company':'Example','title':'Engineer','status':'matched'})
 async def probe(job):
  store.update_job(j,submission_state='pending',status='uncertain')
  return 'closed','Closed',[]
 monkeypatch.setattr(ph,'probe',probe)
 await ph.check(store,j)
 assert store.job(j)['submission_state']=='pending'
 assert store.job(j)['status']=='uncertain'

@pytest.mark.asyncio
async def test_posting_closure_cancels_queued_work_retains_history(store,monkeypatch):
 j,_=store.upsert_job({'company':'Example','title':'Engineer','status':'matched'})
 store.enqueue('apply',j);store.task('review','Check posting','No longer listed',j)
 monkeypatch.setattr(ph,'probe',AsyncMock(return_value=('closed','Employer confirms closure',['https://example.org/job'])))
 await ph.check(store,j)
 assert store.job(j)['status']=='skipped'
 assert store.one('SELECT state FROM run')['state']=='cancelled'
 assert store.one('SELECT state FROM task')['state']=='done'
 assert json.loads(store.one('SELECT evidence FROM posting_check')['evidence'])==['https://example.org/job']

@pytest.mark.asyncio
async def test_available_removes_only_stale_posting_warning(store,monkeypatch):
 j,_=store.upsert_job({'company':'Example','title':'Engineer','status':'review'})
 store.update_job(j,fit={'posting_available':False,'summary':'No longer listed','concerns':['No longer listed','Clearance required']})
 store.task('posting','Check posting','No longer listed',j)
 monkeypatch.setattr(ph,'probe',AsyncMock(return_value=('available','Exact posting open',[])))
 await ph.check(store,j)
 assert store.job(j)['fit']['concerns']==['Clearance required']
 assert store.job(j)['status']=='review'
 assert store.one('SELECT state FROM task')['state']=='done'

@pytest.mark.asyncio
async def test_unknown_checks_back_off_and_do_not_skip(store,monkeypatch):
 j,_=store.upsert_job({'company':'Example','title':'Engineer','url':'https://example.org/job'})
 monkeypatch.setattr(ph,'probe',AsyncMock(side_effect=TimeoutError))
 delays=[]
 for _ in range(4):
  await ph.check(store,j);r=store.one('SELECT * FROM posting_check');delays.append(r['next_check']-r['checked_at'])
 assert delays==[21600,43200,86400,172800]
 assert store.job(j)['status']=='saved'
 assert len(store.rows("SELECT * FROM task WHERE kind='posting'"))==1

@pytest.mark.asyncio
async def test_generic_missing_page_is_not_confirmed_closed(monkeypatch):
 request=httpx.Request('GET','https://example.org/job');response=httpx.Response(404,request=request)
 monkeypatch.setattr(ph,'fetch',AsyncMock(side_effect=httpx.HTTPStatusError('missing',request=request,response=response)))
 result=await ph.probe({'url':str(request.url),'company':'Example','source':'manual','external_key':'abc'})
 assert result[0]=='unknown'

@pytest.mark.asyncio
async def test_board_traversal_visits_new_careers_link_and_deduplicates(store,monkeypatch):
 from app import discovery
 store.set('preferences',{'paused':False})
 store.upsert_job({'company':'Example','url':'https://example.org/team'})
 pages={'https://example.org/team':'<a href="/careers">Careers</a>', 'https://example.org/careers':'<a href="https://jobs.ashbyhq.com/example">Open positions</a>'}
 async def fetch(url,**kw):
  if 'bing.com' in url:return httpx.Response(200,content=b'<rss/>',request=httpx.Request('GET',url))
  return httpx.Response(200,text=pages[url],request=httpx.Request('GET',url))
 monkeypatch.setattr(cb,'fetch',fetch);monkeypatch.setattr(discovery,'fetch_source',AsyncMock(return_value=[{'title':'Engineer'}]))
 await cb.discover(store,'Example')
 assert store.one('SELECT kind,locator FROM source')=={'kind':'ashby','locator':'example'}
 store.execute('UPDATE source SET enabled=0')
 await cb.discover(store,'Example')
 assert len(store.rows('SELECT * FROM source'))==1 and not store.one('SELECT enabled FROM source')['enabled']

@pytest.mark.parametrize('paused,drain',[(True,{}),(False,{'enabled':True,'completed_at':1})])
def test_company_discovery_and_email_respect_pauses_and_completed_batch(store,paused,drain):
 store.set('preferences',{'paused':paused});store.set('application_drain',drain)
 store.upsert_job({'company':'Example'})
 cb.schedule(store);ce.schedule(store)
 assert not store.rows('SELECT * FROM run')
 store.enqueue('company_board',payload={'company':'Example'})
 store.enqueue('contact_email',payload={'person_id':'x'})
 assert store.claim(('company_board','contact_email')) is None

@pytest.mark.parametrize('text,valid',[
 ('Ada Example works at Example. Email Ada Example: ada@example.org',True),
 ('Ada Example works at Example. Email Ada Example: ada@gmail.com',False),
 ('Ada Example works at Example. Contact jobs@example.org',False),
 ('Ada Example works at Example.\nJane Example jane.example@example.org',False),
 ('Ada Example works at Example.\nAda Other ada@example.org',False),
 ('Ada Example works at Example. Email a.example@example.org',True),
 ('Ada Example works at Example.\n\nGrace Other grace@example.org',False),
 ('Ada Example at Example. ada@example.org and ada@other.org',False)])
def test_email_requires_unambiguous_named_professional_source(text,valid):
 result=ce.extract({'name':'Ada Example','company':'Example'},{'url':'https://example.org/team/ada','text':text})
 assert bool(result)==valid

@pytest.mark.asyncio
async def test_email_lookup_continues_after_unavailable_profile():
 async def read(url):
  if url=='https://linkedin.com/in/ada':raise ValueError('Unavailable')
  if 'bing.com' in url:return {'links':[{'url':'https://example.org/team/ada'}]}
  return {'url':url,'text':'Ada Example at Example. Email Ada Example: ada@example.org'}
 result=await ce.lookup({'name':'Ada Example','company':'Example','url':'https://linkedin.com/in/ada'},read)
 assert result['address']=='ada@example.org'

@pytest.mark.parametrize('name',['SAIC','SAIC, Inc.','Science Applications International Corporation'])
def test_employer_exclusion_blocks_submission_even_with_uncapped_volume(store,name):
 store.set('profile',{'employer_exclusions':'SAIC'});store.set('preferences',{'daily_volume_uncapped':True})
 j,_=store.upsert_job({'company':name,'title':'Engineer','status':'matched'})
 assert not company_policy.check(store,j,reserve=True)['allowed']
 assert not store.rows('SELECT * FROM company_slot')

def test_retired_actions_preserve_historical_records(client):
 s=client.app.state.store;j,_=s.upsert_job({'company':'Example','archived':1})
 t=s.task('followup','Follow up','Retain evidence',j,details={'snoozed_until':now()+3600})
 assert client.post('/api/jobs/'+j+'/archive').status_code==400
 assert client.post('/api/tasks/'+t,json={'action':'snooze'}).status_code==400
 assert s.job(j)['archived']==1 and s.one('SELECT state FROM task')['state']=='open'


def test_posting_review_precedes_application_claim(store):
 j,_=store.upsert_job({'company':'Example','status':'matched'})
 store.enqueue('apply',j)
 ph.flag(store,j)
 assert store.claim(('apply',)) is None
 run=store.claim(('posting_check',));assert run['job_id']==j
 store.finish(run['id'])
 store.execute("UPDATE posting_check SET state='unknown' WHERE job_id=?",(j,))
 assert store.claim(('apply',)) is None
 store.execute("UPDATE posting_check SET state='available' WHERE job_id=?",(j,))
 assert store.claim(('apply',))['job_id']==j

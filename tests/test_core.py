import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app.api import create_app
from app.discovery import job_key
from app.mail import Gmail, make_reply
from app.matching import evaluate
from app.net import public_url
from app.profile import Preferences, Profile, readiness
from app.providers import AI, ProviderUnavailable, TemporaryProviderError, object_schema, STR
from app.store import Store, dump, now, uid


@pytest.fixture
def store(tmp_path): return Store(tmp_path/'private')


@pytest.fixture
def client(tmp_path):
    app=create_app(tmp_path/'test-data',run_worker=False,bootstrap=False)
    with TestClient(app) as client:
        response=client.post('/api/auth/register',json={'password':'a-private-test-password'})
        assert response.status_code==200,response.text
        client.headers['X-Career-CSRF']=response.json()['csrf']
        yield client


def test_auth_csrf_and_private_state(tmp_path):
    with TestClient(create_app(tmp_path,run_worker=False,bootstrap=False)) as c:
        assert c.get('/api/state').status_code==401
        assert c.post('/api/auth/register',json={'password':'long-enough-password'},headers={'origin':'https://other.example'}).status_code==403
        response=c.post('/api/auth/register',json={'password':'long-enough-password'})
        assert response.status_code==200
        assert 'HttpOnly' in response.headers['set-cookie']
        assert c.post('/api/jobs',json={'title':'Engineer','company':'Test'}).status_code==403
        c.headers['X-Career-CSRF']=response.json()['csrf']
        assert c.post('/api/jobs',json={'title':'Engineer','company':'Test'}).status_code==200
        assert c.post('/api/auth/register',json={'password':'another-password'}).status_code==409
        assert c.post('/api/auth/logout').status_code==200
        assert c.get('/api/jobs').status_code==401
        assert c.post('/api/auth/login',json={'password':'long-enough-password'}).status_code==200


def test_manual_job_survives_reopen_and_deduplicates(client):
    job={'title':'Backend Engineer','company':'Example Co','url':'https://jobs.lever.co/example/123?utm_source=email','status':'applied','notes':'Applied myself'}
    first=client.post('/api/jobs',json=job).json()
    duplicate=client.post('/api/jobs',json=job).json()
    assert first['created'] and not duplicate['created'] and first['id']==duplicate['id']
    row=client.get('/api/jobs/'+first['id']).json()
    assert row['applied_at'] and row['submission_state']=='manual'
    store=Store(client.app.state.store.root)
    assert store.job(first['id'])['notes']=='Applied myself'
    assert client.get('/api/jobs',params={'q':'Backend','status':'applied'}).json()[0]['id']==first['id']
    assert client.get('/api/jobs',params={'q':'unrelated'}).json()==[]
    exported=client.get('/api/export').json()
    assert exported['jobs'][0]['id']==first['id']
    assert 'secret' not in exported


def test_no_automatic_submissions_before_setup(client):
    response=client.post('/api/worker/start')
    assert response.status_code==400
    assert 'Finish setup' in response.json()['detail']
    assert not all(x['ok'] for x in client.get('/api/state').json()['readiness'])


def test_answer_update_and_uncertain_reconciliation(client):
    async def clean(purpose,prompt,payload,*args):return {'answer':payload['original_answer']}
    client.app.state.ai.decide=clean
    assert client.post('/api/answers',json={'question':'Notice period?','answer':'Two weeks'}).status_code==200
    assert client.post('/api/answers',json={'question':'Notice period?','answer':'Three weeks'}).status_code==200
    rows=client.get('/api/state').json()['answers'];assert len(rows)==1 and rows[0]['answer']=='Three weeks'
    jid=client.post('/api/jobs',json={'title':'Engineer','company':'Test'}).json()['id']
    client.app.state.store.update_job(jid,status='uncertain',submission_state='pending')
    assert client.post('/api/jobs/'+jid+'/approve').status_code==400
    assert client.post('/api/jobs/'+jid+'/reconcile',json={'outcome':'received','evidence':'The employer sent an application receipt.'}).status_code==200
    job=client.get('/api/jobs/'+jid).json();assert job['status']=='applied' and job['submission_state']=='confirmed_manual'
    assert client.post('/api/jobs/'+jid+'/approve').status_code==400


def test_employment_answer_moves_out_of_profile_once(store):
    store.set('profile',{'pine_current':False,'name':'Candidate'})
    reopened=Store(store.root)
    assert reopened.get('profile')=={'name':'Candidate'}
    answer=reopened.one('SELECT * FROM answer')
    assert answer['question']=='Are you still working at Example Systems?'
    assert answer['answer']=='No, ended in June 2025.'
    reopened.execute('UPDATE answer SET answer=? WHERE id=?',('Yes, I returned.',answer['id']))
    assert Store(store.root).one('SELECT * FROM answer')['answer']=='Yes, I returned.'
    reopened.execute('DELETE FROM answer WHERE id=?',(answer['id'],))
    assert Store(store.root).rows('SELECT * FROM answer')==[]


def test_secrets_encrypted_and_queue_dedup(store):
    store.secret('password:example.com','test-only-secret')
    assert store.secret('password:example.com')=='test-only-secret'
    assert 'test-only-secret' not in store.one('SELECT value FROM secret')['value']
    assert store.root.stat().st_mode&0o777==0o700
    assert store.path.stat().st_mode&0o777==0o600
    first=store.enqueue('import',payload={'url':'https://a.example/job'})
    assert first==store.enqueue('import',payload={'url':'https://a.example/job'})
    assert first!=store.enqueue('import',payload={'url':'https://b.example/job'})
    run=store.claim();assert run['id']==first
    assert store.claim()['id']!=first


@pytest.mark.asyncio
async def test_private_urls_rejected():
    for url in ('http://127.0.0.1/','http://169.254.169.254/latest/meta-data','http://localhost/','file:///etc/passwd','http://user:pass@example.com'):
        with pytest.raises(ValueError): await public_url(url)


class FakeCodex:
    def __init__(self): self.calls=0
    async def decide(self,*args): self.calls+=1;return {'answer':'fallback'},{'input_tokens':4,'output_tokens':2}


@pytest.mark.asyncio
async def test_api_credit_exhaustion_switches_once_to_codex(store):
    store.secret('openai_key','test-key')
    store.set('preferences',Preferences(model_api='api-test',model_codex='codex-test').model_dump())
    attempts=[]
    def respond(request): attempts.append(request);return httpx.Response(429,json={'error':{'code':'credit_balance_exhausted'}})
    codex=FakeCodex()
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        ai=AI(store,codex=codex,client=client)
        assert (await ai.decide('test','test',{},object_schema({'answer':STR})))['answer']=='fallback'
        await ai.decide('test','test',{},object_schema({'answer':STR}))
    assert len(attempts)==1 and codex.calls==2
    assert store.get('preferences')['api_exhausted']
    assert len(store.rows('SELECT * FROM usage'))==2


@pytest.mark.asyncio
@pytest.mark.parametrize('reason,expected',[('max_output_tokens',TemporaryProviderError),('content_filter',ProviderUnavailable)])
async def test_incomplete_decisions_are_not_used_and_actual_usage_is_retained(store,reason,expected):
    store.secret('openai_key','fixture-key')
    store.set('preferences',Preferences(provider='api_only',model_api='fixture').model_dump())
    response={'status':'incomplete','incomplete_details':{'reason':reason},'output':[{'content':[{'type':'output_text','text':'{"action":"submit"}'}]}],'usage':{'input_tokens':123,'output_tokens':6000}}
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r:httpx.Response(200,json=response))) as client:
        with pytest.raises(expected) as caught:
            await AI(store,client=client).decide('application','test',{},object_schema({'answer':STR}))
    assert type(caught.value) is expected
    usage=store.one('SELECT * FROM usage')
    assert usage['input_tokens']==123 and usage['output_tokens']==6000 and usage['purpose']=='application'


@pytest.mark.asyncio
async def test_temporary_api_timeout_is_retryable(store):
    store.secret('openai_key','fixture-key')
    def fail(request): raise httpx.ReadTimeout('fixture',request=request)
    async with httpx.AsyncClient(transport=httpx.MockTransport(fail)) as client:
        with pytest.raises(TemporaryProviderError):
            await AI(store,client=client).api('fixture','test',{},object_schema({'answer':STR}))


@pytest.mark.asyncio
async def test_auth_failure_does_not_hide_itself_by_using_subscription(store):
    store.secret('openai_key','bad-key');store.set('preferences',Preferences(model_api='api-test',model_codex='codex-test').model_dump())
    codex=FakeCodex()
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _:httpx.Response(401,json={'error':{'code':'invalid_api_key'}}))) as client:
        with pytest.raises(ProviderUnavailable): await AI(store,codex=codex,client=client).decide('test','test',{},object_schema({'answer':STR}))
    assert codex.calls==0


@pytest.mark.asyncio
async def test_matching_keeps_unknown_hours_for_review(store):
    store.set('profile',Profile().model_dump())
    jid,_=store.upsert_job({'title':'Backend Engineer','company':'Example','status':'discovered','salary_min':120000,'salary_max':150000})
    result={'score':90,'decision':'match','summary':'Good backend fit','reasons':[],'concerns':[],'remote':'yes','eligible_location':'yes','full_time':'yes','hours':'Not specified','hours_compatible':'unclear','on_call':'Rotating on-call','travel':'Occasional','seniority':'Engineer I','benefits':'Health coverage','salary_min':None,'salary_max':None,'currency':'USD','salary_period':'year','evidence':[],'missing_facts':[]}
    class FakeAI:
        async def decide(self,*args,**kwargs): return result
    await evaluate(store,FakeAI(),jid)
    job=store.job(jid)
    assert job['status']=='review' and job['requirements']['on_call']=='Rotating on-call'
    assert job['salary_min']==120000 and job['salary_max']==150000
    assert store.one("SELECT count(*) n FROM run WHERE kind='apply'")['n']==0


def test_restart_never_retries_uncertain_submit(client):
    store=client.app.state.store
    jid,_=store.upsert_job({'company':'Example','title':'Engineer','status':'applying','submission_state':'pending'})
    rid=store.enqueue('apply',jid);assert store.claim()['id']==rid
    client.app.state.worker.recover()
    assert store.job(jid)['status']=='uncertain'
    assert store.one('SELECT state FROM run WHERE id=?',(rid,))['state']=='waiting'
    assert store.one("SELECT kind FROM task WHERE job_id=?",(jid,))['kind']=='submission_uncertain'


@pytest.mark.asyncio
async def test_reply_is_draft_until_explicitly_approved(store):
    jid,_=store.upsert_job({'company':'Example','title':'Engineer'})
    store.execute('INSERT INTO message VALUES(?,?,?,?,?,?,?,?,?,?)',('m1','thread','Recruiter <recruiter@example.com>','Interview','Can you meet?',now(),jid,'interview',dump({'message_id':'<one@example.com>'}),1))
    class FakeAI:
        async def decide(self,*args,**kwargs): return {'body':'Thank you. Tuesday at 2 PM Eastern works.','missing_facts':[]}
    did=await make_reply(store,FakeAI(),'m1','Tuesday at 2 PM Eastern works')
    assert store.one('SELECT state FROM draft WHERE id=?',(did,))['state']=='draft'
    with pytest.raises(ValueError,match='Approve'): await Gmail(store).send_draft(did)


def test_backup_contains_recoverable_vault_not_in_public_export(client):
    store=client.app.state.store;store.secret('test','private-value')
    response=client.post('/api/backup');assert response.status_code==200
    import io,zipfile
    with zipfile.ZipFile(io.BytesIO(response.content)) as z:
        assert 'career.sqlite3' in z.namelist() and 'vault.key' in z.namelist()
    assert b'private-value' not in client.get('/api/export').content
    assert not list((store.root/'backups').iterdir())


def test_canonical_ids_do_not_duplicate_application_links():
    assert job_key('https://jobs.lever.co/company/uuid/apply')==job_key('https://jobs.lever.co/company/uuid')
    assert job_key('https://jobs.ashbyhq.com/company/uuid/application')==job_key('https://jobs.ashbyhq.com/company/uuid')


def test_partial_preferences_preserve_pause_and_provider_state(client):
    store=client.app.state.store
    store.set('preferences',Preferences(paused=True,api_exhausted=True,model_codex='test-model').model_dump())
    assert client.put('/api/preferences',json={'daily_limit':7}).status_code==200
    saved=store.get('preferences')
    assert saved['paused'] and saved['api_exhausted'] and saved['model_codex']=='test-model'
    assert saved['daily_limit']==7
    assert client.put('/api/preferences',json={'paused':False}).status_code==400
    assert client.put('/api/preferences',json={'daily_limit':0}).status_code in (400,422)


def test_manual_status_edit_records_application_date(client):
    jid=client.post('/api/jobs',json={'title':'Backend Engineer','company':'Example','status':'saved'}).json()['id']
    assert client.put('/api/jobs/'+jid,json={'title':'Backend Engineer','company':'Example','status':'applied'}).status_code==200
    job=client.get('/api/jobs/'+jid).json()
    assert job['applied_at'] and job['submission_state']=='manual'


def test_email_send_reconciliation_requires_explicit_outcome(client):
    store=client.app.state.store
    store.execute('INSERT INTO draft VALUES(?,?,?,?,?,?,?,?,?)',('d1',None,None,'recruiter@example.com','Re: Interview','My reviewed reply','uncertain',now(),None))
    store.task('email_uncertain','Check Sent mail','An interrupted send',key='draft:d1',details={'draft_id':'d1'})
    assert client.post('/api/drafts/d1/send').status_code==400
    assert client.post('/api/drafts/d1/reconcile',json={'outcome':'unknown'}).status_code==400
    assert client.post('/api/drafts/d1/reconcile',json={'outcome':'not_sent'}).status_code==200
    assert store.one('SELECT state FROM draft')['state']=='draft'
    assert store.one('SELECT state FROM task')['state']=='done'
    assert client.post('/api/drafts/d1/reconcile',json={'outcome':'not_sent'}).status_code==400


@pytest.mark.asyncio
async def test_compressed_public_feed_decodes_once(monkeypatch):
    import gzip
    import app.net as net
    real_client=httpx.AsyncClient
    transport=httpx.MockTransport(lambda request:httpx.Response(200,headers={'content-encoding':'gzip'},content=gzip.compress(b'{"jobs":[{"title":"Backend Engineer"}]}')))
    monkeypatch.setattr(net.httpx,'AsyncClient',lambda **kwargs:real_client(transport=transport,**kwargs))
    async def valid(*args):pass
    monkeypatch.setattr(net,'public_url',valid)
    response=await net.fetch('https://example.com/jobs')
    assert response.json()['jobs'][0]['title']=='Backend Engineer'


@pytest.mark.asyncio
async def test_missing_posting_stops_queued_application_without_changing_submitted_jobs(store,monkeypatch):
    import app.discovery as discovery
    store.set('preferences',{'paused':False})
    store.execute('INSERT INTO source(id,kind,name,locator) VALUES(?,?,?,?)',('s','greenhouse','Example Co','example'))
    common={'company':'Example Co','title':'Backend Engineer','source':'greenhouse:example'}
    pending,_=store.upsert_job({**common,'external_key':'greenhouse:1','status':'matched'})
    submitted,_=store.upsert_job({**common,'external_key':'greenhouse:2','status':'applied','submission_state':'confirmed'})
    store.enqueue('apply',pending)
    async def empty(source):return []
    monkeypatch.setattr(discovery,'fetch_source',empty)
    store.set('source_expansion_at',now())
    await discovery.scan(store)
    assert store.job(pending)['status']=='matched'
    assert store.one('SELECT state FROM posting_check WHERE job_id=?',(pending,))['state']=='pending'
    assert store.claim(('apply',)) is None
    assert store.claim(('posting_check',))['job_id']==pending
    assert store.job(submitted)['status']=='applied'

import asyncio
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app import networking as n
from app.browser import BrowserRunner
from app.mail import Gmail
from app.profile import Preferences
from app.providers import DailyLimitReached
from app.store import now,uid
from app.worker import Worker
from test_core import store,client
from test_application import application_site,prepared_store


def test_people_groups_follow_origin_and_closed_state(client):
    s=client.app.state.store;s.set('networking_installed',True)
    current,_=s.upsert_job({'company':'ClickHouse','title':'AI Engineer','status':'matched'})
    s.update_job(current,fit={'decision':'match','networking':{'score':85}})
    n.ensure(s,current)
    pid=client.post('/api/people',json={'name':'Current Contact','url':'https://example.com/current','job_id':current}).json()['id']
    def ids(group):return {p['id'] for p in client.get('/api/people?group='+group).json()}
    assert pid in ids('jobs') and pid not in ids('history')
    closed,_=s.upsert_job({'company':'Old','title':'Engineer','status':'rejected'})
    old,_=n.add_person(s,{'name':'Old Contact','url':'https://example.com/old'},job_id=closed)
    assert not ids('history')  # A rejected job does not close its contact.
    # An open application is still open after applying or releasing its hold.
    s.update_job(closed,status='applied',submission_state='confirmed')
    assert old not in ids('history')
    s.execute("UPDATE person SET status='closed' WHERE id=?",(old,))
    assert old in ids('history')
    assert client.get('/api/people?group=general').status_code==400
    assert client.post('/api/people',json={'name':'General Contact','url':'https://example.com/general'}).status_code==400
    # Sharing a contact with one closed role must not close their active work.
    s.execute('INSERT INTO job_person(job_id,person_id,reason) VALUES(?,?,?)',(closed,pid,'Shared'))
    s.update_job(closed,status='rejected')
    assert pid in ids('jobs') and pid not in ids('history')


def test_parallel_claims_skip_same_employer_and_same_job(store):
    ids=[]
    for company,title in [('Acme Inc.','One'),('ACME','Two'),('Other','Three')]:
        jid,_=store.upsert_job({'company':company,'title':title});ids.append(jid);store.enqueue('apply',jid)
    with ThreadPoolExecutor(max_workers=2) as pool:
        claimed=list(pool.map(lambda _:store.claim(('apply',)),range(2)))
    assert {r['job_id'] for r in claimed}=={ids[0],ids[2]}
    assert store.claim(('apply',)) is None
    first=next(r for r in claimed if r['job_id']==ids[0]);store.finish(first['id'])
    assert store.claim(('apply',))['job_id']==ids[1]


@pytest.mark.parametrize('duplicate',[False,True])
def test_simultaneous_submit_reservations_preserve_cap_and_duplicate_guard(store,monkeypatch,duplicate):
    store.set('preferences',Preferences(daily_limit=1,daily_volume_uncapped=duplicate).model_dump())
    browser=BrowserRunner(store,None,None);monkeypatch.setattr(browser,'preflight',lambda *a,**k:None)
    ids=[]
    for i in range(2):
        jid,_=store.upsert_job({'company':str(i),'title':'Engineer','status':'matched',
            'url':f'https://example.org/{i}','apply_url':f'https://jobs.lever.co/example/role-{0 if duplicate else i}'})
        ids.append(jid)
    def reserve(jid):
        try:browser.reserve_submission(jid,store.job(jid)['apply_url']);return 'reserved'
        except (ValueError,DailyLimitReached):return 'blocked'
    with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(reserve,ids))
    assert sorted(results)==['blocked','reserved']
    assert store.one("SELECT count(*) n FROM event WHERE kind='submitting'")['n']==1
    assert store.one('SELECT count(*) n FROM company_slot')['n']==1


@pytest.mark.asyncio
async def test_application_cookies_and_storage_stay_with_the_job(store,application_site):
    url,_=application_site
    ids=[store.upsert_job({'company':str(i),'title':'Engineer','url':url+'?job='+str(i)})[0] for i in range(2)]
    runner=BrowserRunner(store,None,Gmail(store),allow_local=True)
    try:
        for jid,marker in zip(ids,['ALPHA','BETA']):
            session=await runner.session(jid)
            assert await session['page'].evaluate('localStorage.getItem("application")') is None
            assert not await session['context'].cookies()
            await session['page'].evaluate('(v)=>localStorage.setItem("application",v)',marker)
            await session['context'].add_cookies([{'name':'application','value':marker,'url':url}])
            await runner.save(jid)
        await runner.close()
        for jid,marker in zip(ids,['ALPHA','BETA']):
            session=await runner.session(jid)
            assert await session['page'].evaluate('localStorage.getItem("application")')==marker
            assert (await session['context'].cookies())[0]['value']==marker
    finally:await runner.close()


@pytest.mark.asyncio
@pytest.mark.parametrize('pause',[False,True])
async def test_two_live_forms_keep_answers_uploads_and_receipts_separate(tmp_path,application_site,pause):
    url,handler=application_site
    store,one,doc=prepared_store(tmp_path,url)
    store.update_job(one,company='Alpha',title='AI Engineer')
    two,_=store.upsert_job({'company':'Beta','title':'Backend Engineer','url':url+'?beta',
        'status':'matched','fit':'{"decision":"match"}'})
    from app.documents import add_document
    from app.resume_policy import configure
    documents={}
    original=(store.root/doc['path']).read_bytes()
    for jid,name in [(one,'Alpha'),(two,'Beta')]:
        uploaded=add_document(store,name+'.pdf',original+b'\n% '+name.encode()+b'_RESUME_FIXTURE\n')
        documents[jid]=uploaded['id']
    configure(store,documents[one],documents[two])
    arrived=set();gate=asyncio.Event()
    class Planner:
        async def decide(self,purpose,prompt,payload,schema,jid,**kwargs):
            if jid not in arrived:
                arrived.add(jid)
                if len(arrived)==2:
                    if pause:
                        prefs=store.get('preferences');prefs['paused']=True;store.set('preferences',prefs)
                    gate.set()
                await asyncio.wait_for(gate.wait(),10)
            controls=payload['page']['controls'];marker=next(c for c in controls if c['label']=='Application marker')
            if not marker['value']:return {'action':'fill','target':marker['id'],'value':store.job(jid)['company'],'reason':'Job-specific fixture answer','fact_sources':['fixture']}
            file=next(c for c in controls if c['type']=='file')
            if not file['value']:return {'action':'upload','target':file['id'],'value':'resume','reason':'Approved resume'}
            return {'action':'submit','target':next(c['id'] for c in controls if c['tag']=='button'),'reason':'Submit this role'}
    runner=BrowserRunner(store,Planner(),Gmail(store),allow_local=True)
    try:
        for jid in [one,two]:
            page=(await runner.session(jid))['page']
            await page.locator('form').evaluate("e=>e.insertAdjacentHTML('afterbegin','<label>Application marker<input name=marker></label>')")
        await asyncio.wait_for(asyncio.gather(runner.run(one),runner.run(two)),35)
        if pause:
            assert not handler.submissions
            assert all(store.job(j)['status']=='matched' and store.job(j)['submission_state']=='none' for j in [one,two])
            return
        assert len(handler.submissions)==2 and all(b'filename=' in body for body in handler.submissions)
        assert sum(b'Alpha' in body and b'Beta' not in body for body in handler.submissions)==1
        assert sum(b'Beta' in body and b'Alpha' not in body for body in handler.submissions)==1
        assert sum(b'Alpha_RESUME_FIXTURE' in body for body in handler.submissions)==1
        assert sum(b'Beta_RESUME_FIXTURE' in body for body in handler.submissions)==1
        for jid,name in [(one,'Alpha'),(two,'Beta')]:
            job=store.job(jid)
            assert job['submission_state']=='confirmed' and job['status']=='applied'
            assert job['answers']['Application marker']['value']==name
            assert job['document_id']==documents[jid]
            assert store.one("SELECT count(*) n FROM event WHERE kind='submitted' AND job_id=?",(jid,))['n']==1
        # Running the same jobs again must not submit either form twice.
        for jid in [one,two]:
            with pytest.raises(ValueError):await runner.run(jid)
        assert len(handler.submissions)==2
    finally:await runner.close()


@pytest.mark.asyncio
async def test_shared_ats_codes_never_cross_employers(store):
    gmail=Gmail(store);gmail.sync=AsyncMock()
    for company,code in [('Alpha','123456'),('Beta','654321')]:
        store.execute('INSERT INTO message VALUES(?,?,?,?,?,?,?,?,?,?)',(uid(),'thread','no-reply@ashbyhq.com','Security code for '+company,'Your verification code is '+code,now(),None,'verification','{}',1))
    codes=await asyncio.gather(*(gmail.verification_code('jobs.ashbyhq.com',now()-60,company=c) for c in ['Alpha','Beta']))
    assert codes==['123456','654321']


@pytest.mark.asyncio
async def test_worker_starts_two_appliers_and_recovers_both_on_stop(store,monkeypatch):
    store.set('preferences',Preferences(paused=False).model_dump())
    worker=Worker(store,SimpleNamespace(codex=SimpleNamespace(close=AsyncMock())),SimpleNamespace(close=AsyncMock(),manual_active=lambda _:False),None,None)
    worker.research.start=AsyncMock();worker.research.stop=AsyncMock()
    monkeypatch.setattr('app.worker.readiness',lambda _:[])
    gate=asyncio.Event();started=[]
    async def perform(run):started.append(run);await gate.wait()
    async def schedule():await gate.wait()
    worker.perform=perform;worker.schedule=schedule
    for company in ['Alpha','Beta']:
        jid,_=store.upsert_job({'company':company,'title':'Engineer','status':'matched','fit':'{"decision":"match"}'})
        store.enqueue('apply',jid)
    await worker.start()
    try:
        for _ in range(100):
            if len(started)==2:break
            await asyncio.sleep(.01)
        assert len(started)==2 and len({r['job_id'] for r in started})==2
        assert len(store.get('worker_lanes'))==2
    finally:await worker.stop()
    assert not store.one("SELECT id FROM run WHERE state='running'")
    assert store.one("SELECT count(*) n FROM run WHERE kind='apply' AND state='queued'")['n']==2

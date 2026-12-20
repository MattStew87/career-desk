"""Drive the real worker lane and authenticated People endpoints without external access."""
import asyncio
from collections import Counter
from unittest.mock import AsyncMock

import httpx
import pytest

from app import hunter, networking, net
from app.proactive import api, sessions
from app.providers import TemporaryProviderError
from app.store import Store, now
from test_networking_api import client


def prospect(i):
    return dict(name=f'Person {i}',url=f'https://www.linkedin.com/in/person-{i}',
                role='Data engineer',company='Group '+str(i%31),category='Data engineering',
                score=61+i%36,affiliations=['Example University'] if i%2 else [],
                audience='opportunity' if i%4==0 else 'relationship',
                sources=[{'url':'https://example.org/conference','quote':f'Project {i}'}])


class Pool:
    pages = 4

    def __init__(self,*args):
        self.peak = self.running = 0
        self.searched = []

    async def discover(self,page):
        self.searched.append(page)
        return [prospect(i) for i in range(40*page,40*(1+page))] + [prospect(0)]

    async def prepare(self,person):
        self.running += 1
        self.peak = max(self.peak,self.running)
        await asyncio.sleep(.001)
        self.running -= 1
        i = person['name'].split()[-1]
        if i=='35':
            raise ValueError('Project ownership unverified.')
        return dict(person,method='connect',initial='Longer note about project '+i,linkedin='Question on '+i,
                    followup='Still curious about '+i,subject='Project '+i,why='Built the feed '+i)

    async def regenerate(self,person):
        return dict(initial='Another angle',linkedin='New short version',followup='New follow-up',subject='New subject')


async def finish(engine):
    for _ in range(80):
        session = sessions.latest(engine.store)
        if session['state']!='running':
            return session
        await engine.run(engine.pipe,session)
    pytest.fail('Session did not terminate')


@pytest.fixture
def engine(client,monkeypatch):
    lane = client.app.state.worker.proactive
    lane.store.set('preferences',{'paused':True})
    lane.store.secret('hunter_key','synthetic')
    lane.pipe = Pool()
    lane.factory = lambda *a:lane.pipe
    monkeypatch.setattr(hunter,'_get',AsyncMock(side_effect=AssertionError('No Hunter requests')))
    return lane


@pytest.mark.asyncio
async def test_ranked_two_sessions_replenishment_and_independent_controls(client,engine):
    s = engine.store
    post = lambda a:client.post('/api/networking/session',json={'action':a})
    first = post('start').json()
    assert first['goal']==50 and post('start').status_code==400
    await engine.run(engine.pipe,first)
    post('pause')
    assert sessions.latest(s)['state']=='paused'
    sessions.ingest(s,first,[prospect(888)])
    assert not s.one("SELECT 1 FROM network_candidate WHERE url LIKE '%888'")
    engine.store = Store(s.root)
    post('resume')
    for _ in range(4):
        await engine.run(engine.pipe,sessions.latest(s))
    assert 0 < client.get('/api/networking').json()['total'] < 50
    result = await finish(engine)
    assert result['prepared']==50 and result['discovered']==160 and result['failed']==1
    assert result['state']=='finished' and engine.pipe.searched==[0,1,2,3]
    assert engine.pipe.peak==3 and s.get('preferences')['paused']
    assert s.one('SELECT error FROM network_candidate WHERE state="failed"')['error']=='Project ownership unverified.'
    page = client.get('/api/networking').json()
    assert page['total']==50 and page['analytics']['weekly']==0
    assert max(Counter(p['company'] for p in page['items']).values())<=3
    assert any(int(p['name'].split()[-1])>130 for p in page['items'])
    scores=[p['score'] for p in page['items']]
    assert scores==sorted(scores,reverse=True)
    assert 8 <= sum(p['audience']=='opportunity' for p in page['items']) <= 20
    url = '/api/networking/'+page['items'][0]['id']
    assert client.patch(url,json={'status':'skipped'}).json()['status']=='skipped'
    assert client.get('/api/networking').json()['replenish']==1
    assert post('replenish').json()['goal']==1 and (await finish(engine))['prepared']==1
    assert post('replenish').status_code==400 and engine.pipe.searched==[0,1,2,3]
    assert post('start').status_code==200
    second = await finish(engine)
    assert second['prepared']==50 and second['discovered']==0
    assert s.one('SELECT count(*) n FROM person')['n']==101
    assert client.get('/api/networking',params={'session':first['id'],'status':'all'}).json()['total']==50
    assert client.get('/api/networking',params={'offset':50}).json()['total']==100
    assert not s.one('SELECT 1 FROM run') and not s.one('SELECT 1 FROM networking_job')
    hunter._get.assert_not_awaited()


@pytest.mark.asyncio
async def test_profile_drafts_history_and_job_share_one_identity(client,engine):
    s = engine.store
    start = sessions.change(s,'start')
    person = prospect(72)
    sessions.ingest(s,start,[person])
    engine.pipe.pages=1
    await engine.run(engine.pipe,sessions.latest(s))
    row = client.get('/api/networking?search=Person+72&category=Data+engineering&method=connect').json()['items'][0]
    pid = row['id']
    url = '/api/networking/'+pid
    assert client.post('/api/people/'+pid+'/email').status_code==400
    assert client.post('/api/people/'+pid+'/hunter').status_code==400
    hunter._get.assert_not_awaited()
    assert client.patch(url,json={'linkedin':'x'*201}).status_code==400
    assert client.patch(url,json={'send':True}).status_code==400
    assert client.post(url+'/regenerate').json()['initial']=='Another angle'
    assert client.patch(url,json={'updated_at':row['updated_at'],'notes':'stale'}).status_code==400
    assert client.patch(url,json={'notes':'Ask about ingestion','linkedin':'My edited note'}).status_code==200
    assert client.patch(url,json={'status':'contacted','message':'My edited note','method':'connect'}).status_code==200
    assert client.get('/api/networking').json()['analytics']['weekly']==1
    jid,_=s.upsert_job({'company':'Group 10','title':'Data Engineer','status':'matched'})
    s.update_job(jid,fit={'decision':'match','score':95,'networking':{'score':90}})
    networking.ensure(s,jid)
    run=s.one('SELECT * FROM research_run')
    networking.complete(s,run,[{**person,'url':person['url'].upper().replace('HTTPS://WWW.LINKEDIN.COM/IN/','https://www.linkedin.com/in/')+'/?trk=demo'}])
    job = client.get('/api/people/'+pid).json()
    assert job['proactive'] and job['notes']=='Ask about ingestion'
    assert job['history'][0]['message']=='My edited note'
    assert client.get(url).json()['jobs'][0]['id']==jid
    assert client.patch('/api/people/'+pid,json={'status':'replied'}).status_code==200
    assert client.get(url).json()['status']=='replied'
    for path,stage in [(url,'scheduled'),('/api/people/'+pid,'completed'),(url,'opportunity')]:
        assert client.patch(path,json={'status':stage}).status_code==200
        job = client.get('/api/people/'+pid).json()
        other = client.get(url).json()
        assert job['status']==other['status']==stage
        assert job['history']==other['history'] and job['notes']==other['notes']=='Ask about ingestion'
        assert [r['status'] for r in client.get('/api/people').json()]==[stage]
    assert client.patch(url,json={'status':'followed_up'}).status_code==400
    assert client.post(url+'/regenerate').status_code==400
    assert s.one('SELECT state FROM networking_job')['state']=='held'
    assert not s.one("SELECT 1 FROM run WHERE kind='apply'")
    assert s.one('SELECT count(*) n FROM person')['n']==1


@pytest.mark.asyncio
async def test_interrupted_search_resumes_only_in_people_lane(client,engine):
    s = engine.store
    gate = asyncio.Event()
    async def slow(page):
        gate.set()
        await asyncio.sleep(60)
    engine.pipe.discover = slow
    engine.start()
    try:
        result = client.post('/api/networking/session',json={'action':'start'})
        engine.wake.set()
        await asyncio.wait_for(gate.wait(),2)
        assert result.json()['state']=='running'
        sessions.change(s,'pause')
        engine.wake.set()
    finally:
        await engine.stop()
    assert sessions.latest(s)['state']=='paused'
    assert sessions.latest(s)['page']==0
    sessions.change(s,'resume')
    engine.store=Store(s.root)
    engine.pipe = Pool()
    engine.pipe.pages=1
    engine.start()
    try:
        async with asyncio.timeout(8):
            while sessions.latest(s)['state']!='finished':
                await asyncio.sleep(.01)
    finally:
        await engine.stop()
    assert sessions.latest(s)['prepared']==39 and s.get('preferences')['paused']


@pytest.mark.asyncio
async def test_shared_outage_backs_off_then_pauses(engine):
    engine.pipe.discover=AsyncMock(side_effect=TemporaryProviderError('rate limited'))
    sessions.change(engine.store,'start')
    for _ in range(3):
        await engine.run(engine.pipe,sessions.latest(engine.store))
    assert sessions.latest(engine.store)['state']=='paused'
    assert sessions.latest(engine.store)['page']==0
    assert engine.pipe.discover.await_count==3


@pytest.mark.asyncio
async def test_public_reader_rejects_redirect_to_hunter(monkeypatch):
    from app.contact_email import public_read
    seen=[]
    async def send(self,request,**kw):
        seen.append(str(request.url))
        return httpx.Response(302,headers={'Location':'https://api.hunter.io/v2/account'},request=request)
    monkeypatch.setattr(httpx.AsyncClient,'send',send)
    monkeypatch.setattr(net,'public_url',AsyncMock())
    with pytest.raises(ValueError,match='excluded'):
        await public_read('https://example.org/team')
    assert seen==['https://example.org/team']


@pytest.mark.asyncio
async def test_unavailable_profile_defers_without_blocking_other_people(engine):
    from app.research_access import ResearchUnavailable
    s = engine.store
    run = sessions.change(s,'start')
    engine.pipe.pages=1
    sessions.ingest(s,run,[prospect(2),prospect(3),prospect(4)])
    prepare=engine.pipe.prepare
    async def restricted(candidate):
        if candidate['name']=='Person 4':
            raise ResearchUnavailable('Verification required')
        return await prepare(candidate)
    engine.pipe.prepare=restricted
    result = await finish(engine)
    assert result['prepared']==2 and result['failed']==1
    assert s.one("SELECT state FROM network_candidate WHERE url LIKE '%-4'")['state']=='deferred'
    sessions.change(s,'start')
    sessions.change(s,'pause')
    assert sessions.change(s,'finish')['state']=='finished'
    assert api.overview(s)['total']==2

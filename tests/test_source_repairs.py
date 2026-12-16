from unittest.mock import AsyncMock
import httpx
import pytest
from app import company_boards as cb, discovery
from app.store import now
from test_core import store


def setup_board(store,monkeypatch,status):
    store.set('preferences',{'paused':False})
    store.set('source_expansion_at',now())
    store.execute("INSERT INTO source(id,name,kind,locator) VALUES('one','Example','greenhouse','example')")
    cb.record(store,'Example','existing',sources=['one'])
    request=httpx.Request('GET','https://boards-api.greenhouse.io/v1/boards/example/jobs')
    async def probe(source):
        if source['kind']=='greenhouse':
            httpx.Response(status,request=request).raise_for_status()
            return []
        return [dict(company='Example',title='Engineer',location='Remote',description='Build systems',
                     url='https://jobs.ashbyhq.com/example/123',apply_url='https://jobs.ashbyhq.com/example/123/application')]
    monkeypatch.setattr(discovery,'fetch_source',AsyncMock(side_effect=probe))
    monkeypatch.setattr(cb,'fetch',AsyncMock(return_value=httpx.Response(200,text='<rss/>')))


@pytest.mark.asyncio
@pytest.mark.parametrize('status',[404,410])
async def test_retired_then_new_evidence(store,monkeypatch,status):
    setup_board(store,monkeypatch,status)
    store.upsert_job(dict(company='Example',url='https://job-boards.greenhouse.io/example/1'))
    await discovery.scan(store)
    assert not store.rows('SELECT * FROM source')
    check=store.get('company_board_checks')['example']
    assert check['state']=='not_found' and check['auto_stopped'] and not check['sources']
    assert store.one("SELECT details FROM event WHERE kind='source_repair'")
    store.upsert_job(dict(company='Example',url='https://job-boards.greenhouse.io/example/2'))
    cb.schedule(store)
    await discovery.scan(store)
    assert not store.rows("SELECT * FROM run WHERE kind='company_board'")
    cb.fetch.assert_awaited_once()
    store.upsert_job(dict(company='Example',url='https://jobs.ashbyhq.com/example/123'))
    cb.schedule(store)
    assert store.one("SELECT * FROM run WHERE kind='company_board'")
    await cb.discover(store,'Example')
    assert store.one('SELECT kind FROM source')['kind']=='ashby'
    assert store.get('company_board_checks')['example']['state']=='found'


@pytest.mark.asyncio
@pytest.mark.parametrize('status',[200,403,429,500,503])
async def test_temporary_or_empty(store,monkeypatch,status):
    setup_board(store,monkeypatch,status)
    await discovery.scan(store)
    assert store.one('SELECT enabled FROM source')['enabled']
    cb.fetch.assert_not_awaited()
    if status!=200:assert str(status) in store.one('SELECT last_error FROM source')['last_error']


@pytest.mark.asyncio
@pytest.mark.parametrize('mode',['valid','paused','disabled','incomplete'])
async def test_verified_switch(store,monkeypatch,mode):
    setup_board(store,monkeypatch,404)
    store.upsert_job(dict(company='Example',url='https://jobs.ashbyhq.com/example/123'))
    if mode=='disabled':
        store.execute("INSERT INTO source(id,name,kind,locator,enabled) VALUES('two','Example','ashby','example',0)")
    probe=discovery.fetch_source
    async def intercept(source):
        jobs=await probe(source)
        if mode=='paused':store.set('preferences',{'paused':True})
        if mode=='incomplete':jobs[0]['location']=''
        return jobs
    monkeypatch.setattr(discovery,'fetch_source',intercept)
    await discovery.scan(store)
    rows=store.rows('SELECT id,kind,enabled FROM source')
    if mode=='valid':assert rows==[dict(id='one',kind='ashby',enabled=1)]
    if mode=='disabled':assert rows==[dict(id='two',kind='ashby',enabled=0)]
    if mode=='paused':assert rows==[dict(id='one',kind='greenhouse',enabled=1)]
    if mode=='incomplete':assert not rows


def test_prior_receipt_preserved(store):
    old,_=store.upsert_job(dict(url='https://primeintellect.one/careers/123',status='applied'))
    assert store.upsert_job(dict(url='https://jobs.ashbyhq.com/PrimeIntellect/123',external_key='ashby:123'))==(old,False)
    assert store.job(old)['status']=='applied'
    assert ('ashby','Cribl','cribl') in discovery.SEED_SOURCES


@pytest.mark.asyncio
async def test_weekly_does_not_readd_retired_board(store,monkeypatch):
    setup_board(store,monkeypatch,410)
    await discovery.scan(store)
    monkeypatch.setattr(discovery,'watchlist_candidates',AsyncMock(return_value=[
        dict(kind='greenhouse',name='Example',locator='example')]))
    monkeypatch.setattr(discovery,'fetch',AsyncMock(return_value=httpx.Response(200,json={'hits':[]})))
    discovery.fetch_source.reset_mock()
    assert await discovery.expand_sources(store)==0
    discovery.fetch_source.assert_not_awaited()

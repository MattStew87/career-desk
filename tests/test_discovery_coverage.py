"""Local fixture boards only. Scan totals count postings, never successful applications."""
import json
import threading
from types import SimpleNamespace
from unittest.mock import AsyncMock
from urllib.parse import unquote

import pytest

from app import discovery, generated_readers, job_import, regional_boards, roles, venturefizz
from app.research import Research
from app.store import now
from test_core import store


@pytest.mark.asyncio
@pytest.mark.parametrize('kind', ['greenhouse', 'lever', 'lever_eu'])
async def test_publication_only_and_off_loop_html(monkeypatch, kind):
    timestamp = '2026-01-01T00:00:00+00:00'
    url = 'https://example.org/jobs/123'
    if kind == 'greenhouse':
        row = dict(title='Data Engineer', id=1, absolute_url=url, content='hello', updated_at=timestamp)
        payload = {'jobs': [dict(row, first_published=timestamp), row]}
    else:
        row = dict(text='Data Engineer', id=1, hostedUrl=url, applyUrl=url, createdAt=1767225600000,
                   lists=[dict(content='hello')])
        payload = [dict(row, publishedAt=1767225600000), row]
    monkeypatch.setattr(discovery, 'fetch', AsyncMock(return_value=SimpleNamespace(json=lambda: payload)))
    threads = []
    def plain(text):
        threads.append(threading.get_ident())
        return text
    monkeypatch.setattr(discovery, 'plain', plain)
    dated, undated = await discovery.fetch_source(dict(kind=kind, locator='example', name='Example'))
    assert dated.get('posted_at') == timestamp and not undated.get('posted_at')
    assert threads and threading.get_ident() not in threads


@pytest.mark.asyncio
async def test_generated_rotates_past_first_page_and_keeps_validation_bounded(monkeypatch):
    url = 'https://example.org/jobs'
    html = ''.join(f'<a href="/jobs/{i}">Data Engineer</a>' for i in range(120))
    source = dict(name='Example', locator=json.dumps(generated_readers.propose(url, html)))
    monkeypatch.setattr(generated_readers, 'read', AsyncMock(return_value=(url, html)))
    async def detail(link, company):
        return int(link.split('/')[-1])
    monkeypatch.setattr(generated_readers, 'detail', detail)
    assert await generated_readers.fetch_jobs(dict(source, validation_limit=2)) == [0, 1]
    seen = set()
    for _ in range(6):
        page = await generated_readers.fetch_jobs(source)
        assert len(page) <= 40 and page[0] == 0
        seen.update(page)
    assert seen == set(range(120))


def test_regional_matching_links_survive_until_rotation():
    html = ''.join(f'<h2 class="job-title"><a href="/job/{i}">Data Engineer</a></h2>' for i in range(70))
    assert len(regional_boards.links('https://builtin.com/jobs/washington-dc', html)) == 70
    assert len(venturefizz.links(html)) == 70


@pytest.mark.asyncio
async def test_scan_reports_funnel_and_skips_in_flight_disabled_source(store, monkeypatch):
    store.set('source_expansion_at', now())
    store.set('preferences', {'paused': False})
    for name in ('first', 'disabled', 'failed'):
        store.execute("INSERT INTO source(id,name,kind,locator) VALUES(?,?,'careers',?)",
                      (name, name, 'https://example.org/'+name))
    async def fake(source):
        if source['id'] == 'disabled':
            store.execute("UPDATE source SET enabled=0 WHERE id='disabled'")
        if source['id'] == 'failed':
            raise ValueError('bad feed')
        good = dict(title='Data Engineer', description='Build reliable data pipelines', company='Example',
                    url=source['locator']+'/1', location='Remote')
        return [good, good.copy(), dict(good, title='Nurse'), dict(good, title='Senior Data Engineer')]
    monkeypatch.setattr(discovery, 'fetch_source', fake)
    assert await discovery.scan(store) == 1
    totals = json.loads(store.one("SELECT details FROM event WHERE kind='scan'")['details'])
    assert totals['listings'] == 4 and totals['excluded_title'] == totals['excluded_rules'] == 1
    assert totals['duplicates'] == totals['candidates'] == totals['errors'] == 1
    assert store.one("SELECT count(*) n FROM job")['n'] == 1


@pytest.mark.asyncio
async def test_daily_browser_search_both_tracks_skips_known_and_shares_page_budget(store, monkeypatch):
    store.set('daily_sessions', True)
    store.set('preferences', {'paused': False})
    known = 'https://www.linkedin.com/jobs/view/12345'
    store.upsert_job(dict(title='Data Engineer', company='Example', url=known))
    reads = []
    async def read(url):
        reads.append(url)
        if '/jobs/search/' in url:
            return {'links': [{'url':known,'label':'Data Engineer'}] + [
                dict(url=f'https://www.linkedin.com/jobs/view/{i}', label='Data Engineer')
                for i in range(22222, 22232)]}
        return dict(title='Data Engineer')
    importer = AsyncMock()
    monkeypatch.setattr(job_import, 'import_posting', importer)
    await Research(store, None, None).discover(read, {'linkedin'}, page_budget=6)
    assert len(reads) == 6 and known not in reads and importer.await_count == 4
    assert all(any(roles.search_focus(i) in unquote(url) for url in reads) for i in range(2))
    assert len(set(reads)) == 6


@pytest.mark.asyncio
@pytest.mark.parametrize('target', ['https://builtin.com/job/example/123', 'https://www.builtin.com/login',
                                    'https://employer.example/jobs', 'https://jobs.lever.co/example/123'])
async def test_builtin_redirect_must_resolve_to_external_job(target, store, monkeypatch):
    url = 'https://builtin.com/job/example/123'
    route = url+'?handler=ApplyRedirect'
    node = dict(title='Data Engineer', hiringOrganization=dict(name='Example'), description='Build services. '*20)
    node['@type']='JobPosting'
    html = '<script type="application/ld+json">'+json.dumps(node)+'</script><a href="'+route+'">Apply</a>'
    async def read(link):
        return (url, html) if link == url else (link, '<a href="'+url+'">Data Engineer</a>')
    monkeypatch.setattr(regional_boards, 'read', read)
    fetch = AsyncMock(return_value=SimpleNamespace(url=target))
    monkeypatch.setattr(regional_boards, 'fetch', fetch)
    job, = await regional_boards.fetch_jobs('https://builtin.com/jobs/washington-dc')
    jid,_ = store.upsert_job(dict(job, apply_url=route, status='queued'))
    if target.startswith('https://jobs.lever.co/'):
        assert job['apply_url'] == target
        assert await discovery.refresh_application_route(store, jid)
        assert store.job(jid)['apply_url'] == target
    else:
        assert job['apply_url'] == ''
        with pytest.raises(discovery.PostingReviewRequired, match='Built In'):
            await discovery.refresh_application_route(store, jid)
        assert store.job(jid)['submission_state'] == 'none'
    assert all(call.args[0] == route for call in fetch.await_args_list)


@pytest.mark.asyncio
async def test_board_detail_budget_ignores_known_urls_and_persists_cursor(store, monkeypatch):
    url = 'https://example.org/jobs'
    html = ''.join(f'<a href="/jobs/{i}">Data Engineer</a>' for i in range(50))
    store.set('source_expansion_at', now())
    store.set('preferences', {'paused': False})
    store.execute("INSERT INTO source(id,name,kind,locator) VALUES('one','Example','generated',?)",
                  (json.dumps(generated_readers.propose(url, html)),))
    store.upsert_job(dict(url=url+'/0', company='Example', title='Data Engineer', status='skipped'))
    visited = []
    async def detail(link, company):
        visited.append(link)
        return dict(url=link, company=company, title='Sales Engineer', description='Example')
    monkeypatch.setattr(generated_readers,'read',AsyncMock(return_value=(url,html)))
    monkeypatch.setattr(generated_readers,'detail',detail)
    assert await discovery.scan(store) == 0
    assert len(visited) == 32 and url+'/0' not in visited
    assert await discovery.scan(store) == 0
    assert len(set(visited)) == 49 and url+'/0' not in visited
    for row in store.rows("SELECT details FROM event WHERE kind='scan'"):
        details=json.loads(row['details'])
        assert details['known_links'] == details['partial'] == 1 and details['listings'] == 32


@pytest.mark.asyncio
async def test_public_reader_skips_redundant_soup_and_runs_required_parse_off_loop(monkeypatch):
    from app import public_reader
    threads = []
    def check(html):
        threads.append(threading.get_ident())
        return True
    monkeypatch.setattr(public_reader, '_has_careers_link', check)
    url='https://example.org/board'
    monkeypatch.setattr(public_reader,'fetch', AsyncMock(return_value=SimpleNamespace(url=url, text='hello')))
    assert await public_reader.read(url)==(url,'hello')
    assert threads == []
    assert await public_reader.read(url,require_links=True)==(url,'hello')
    assert len(threads)==1 and threading.get_ident() not in threads


@pytest.mark.asyncio
async def test_browser_enforces_pause_and_stops_detail_reads_mid_batch(store, monkeypatch):
    store.set('daily_sessions', True)
    store.set('preferences', {'paused': False})
    calls = []
    async def read(url):
        calls.append(url)
        if '/jobs/search/' in url:
            return {'links':[dict(url='https://www.linkedin.com/jobs/view/55555',label='Data Engineer')]}
        store.set('preferences', {'paused': True})
        return dict(title='Data Engineer')
    importer=AsyncMock()
    monkeypatch.setattr(job_import,'import_posting',importer)
    await Research(store,None,None).discover(read,{'linkedin'})
    assert len(calls)==3
    importer.assert_not_called()


@pytest.mark.asyncio
async def test_plain_feed_respects_bad_generated_reader_isolation(store,monkeypatch):
    store.set('source_expansion_at',now())
    store.set('preferences',{'paused':False})
    store.execute("INSERT INTO source(id,name,kind,locator) VALUES ('bad','Invalid','generated','{broken')")
    store.execute("INSERT INTO source(id,name,kind,locator) VALUES ('good','Good','careers','https://example.org')")
    monkeypatch.setattr(discovery,'fetch_source',AsyncMock(return_value=[]))
    assert await discovery.scan(store)==0
    assert store.one("SELECT last_error FROM source WHERE id='bad'")['last_error']
    assert store.one("SELECT last_checked FROM source WHERE id='good'")['last_checked']


@pytest.mark.asyncio
async def test_no_cross_host_apply_redirect_anchor(monkeypatch):
    url='https://builtin.com/job/example/123'
    node=dict(title='Data Engineer', hiringOrganization=dict(name='Example'), description='Build services. '*20)
    node['@type']='JobPosting'
    html='<script type="application/ld+json">'+json.dumps(node)+'</script>'
    html+='<a href="https://other.example/job/123?handler=ApplyRedirect">Apply</a>'
    job=regional_boards.parse(url,html)
    probe=AsyncMock()
    monkeypatch.setattr(regional_boards,'fetch',probe)
    assert await regional_boards.builtin_destination(job)==''
    probe.assert_not_awaited()


def test_slow_reader_rotates_even_when_time_limit_hits_before_page_limit():
    source={}
    urls=list(range(20))
    first=discovery.detail_window(source,urls,60)
    discovery.advance_window(source,8)
    second=discovery.detail_window(source,urls,60)
    assert first[:8]==urls[:8]
    assert second[:8]==urls[:4]+urls[8:12]


@pytest.mark.asyncio
@pytest.mark.parametrize('path', ['jobs/1234', 'jobs/12340', 'login'])
async def test_handshake_import_checks_each_redirect_and_final_identity(monkeypatch,path):
    source='https://app.joinhandshake.com/stu/jobs/1234'
    target='https://campus.joinhandshake.com/'+path
    fetch=AsyncMock(return_value=SimpleNamespace(url=target,text='<h1>Role</h1><main>'+'Build. '*30+'</main>'))
    monkeypatch.setattr(discovery,'fetch',fetch)
    if path=='jobs/1234':
        assert (await discovery.import_url(source))['external_key']=='handshake:1234'
    else:
        with pytest.raises(ValueError):
            await discovery.import_url(source)
    guard=fetch.await_args.kwargs['allow_url']
    assert guard(source) and guard(target)==(path=='jobs/1234')
    assert not guard('https://example.org/jobs/1234')


def test_daily_screen_defers_unresolved_builtin():
    url='https://builtin.com/job/example/123'
    jobs=[dict(title='Data Engineer',company='Example',location='Remote',description='Build data pipelines',
               url=url,apply_url=route) for route in ('',url+'?handler=ApplyRedirect','https://jobs.lever.co/example/123')]
    accepted,counts=discovery._screen(jobs,{},True)
    assert counts['unresolved']==2 and [job for job,_ in accepted]==[jobs[-1]]


@pytest.mark.asyncio
async def test_daily_pause_keeps_completed_boards_and_restores_unfinished(store,monkeypatch):
    from app import sessions
    store.set('preferences',{'paused':True})
    store.set('source_expansion_at',now())
    store.set('daily_sessions', True)
    sessions.action(store,'start',{'id':None})
    bid=store.one('SELECT id FROM daily_batch')['id']
    for i in range(5):
        store.execute("INSERT INTO source(id,name,kind,locator) VALUES(?,?,'careers',?)",
                      (str(i),str(i),'https://example.org/'+str(i)))
    visits=[]
    async def board(source):
        visits.append(source['id'])
        if len(visits)==5:sessions.action(store,'pause',{'id':bid})
        return [dict(company='Example',title='Data Engineer',location='Remote',description='Build data pipelines',
                     url=source['locator']+'/jobs/123')]
    monkeypatch.setattr(discovery,'fetch_source',board)
    with pytest.raises(discovery.ScanPaused):
        await discovery.scan(store)
    assert not store.one("SELECT * FROM event WHERE kind='scan'")
    assert store.one('SELECT count(*) n FROM batch_item')['n']==4
    sessions.action(store,'resume',{'id':bid})
    assert await discovery.scan(store)==5
    assert len(visits)==6 and visits[-2]==visits[-1]
    details=json.loads(store.one("SELECT details FROM event WHERE kind='scan'")['details'])
    assert details['listings']==details['candidates']==details['checked']==5 and details['duplicates']==0


@pytest.mark.asyncio
async def test_browser_search_requeues_only_with_remaining_budget(store,monkeypatch):
    from app import sessions
    store.set('preferences',{'paused':True})
    store.set('daily_sessions',True)
    store.set('research_browser_mode','research')
    store.set('networking_installed',True)
    sessions.action(store,'start',{'id':None})
    bid=store.one('SELECT id FROM daily_batch')['id']
    research=Research(store,None,None)
    monkeypatch.setattr(research,'connection_snapshot',AsyncMock(return_value=[{'site':'linkedin','state':'connected'}]))
    async def read(*args,**kwargs):
        sessions.action(store,'pause',{'id':bid})
        return {'links':[]}
    monkeypatch.setattr(research.client,'call',read)
    await research.perform(research.next_run())
    row=store.one('SELECT state,pages FROM research_run')
    assert row=={'state':'queued','pages':1}
    assert research.next_run() is None
    sessions.action(store,'resume',{'id':bid})
    monkeypatch.setattr(research.client,'call',AsyncMock(return_value={'links':[]}))
    await research.perform(research.next_run())
    assert store.one('SELECT state,pages FROM research_run')=={'state':'done','pages':3}


@pytest.mark.asyncio
async def test_builtin_import_does_not_pass_through_redirect(store,monkeypatch):
    url='https://builtin.com/job/example/123'
    node=dict(title='Data Engineer', hiringOrganization=dict(name='Example'), description='Build services. '*20)
    node['@type']='JobPosting'
    html='<script type="application/ld+json">'+json.dumps(node)+'</script><a href="?handler=ApplyRedirect">Apply</a>'
    monkeypatch.setattr(discovery,'fetch',AsyncMock(return_value=SimpleNamespace(url=url,text=html)))
    monkeypatch.setattr(regional_boards,'fetch',AsyncMock(return_value=SimpleNamespace(url=url)))
    result=await discovery.import_url(url)
    assert result['apply_url']==''

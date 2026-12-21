import asyncio
import copy
import json
from unittest.mock import AsyncMock
import pytest
from test_core import store
from app import generated_readers as gr

BOARD='https://example.org/careers'
LISTING='<a href="/opportunities/one">Software Engineer</a><a href="/opportunities/two">Data Engineer</a><a href="/privacy">Privacy policy</a>'

def posting(title='Software Engineer',location='Boston, MA'):
 return '<script type="application/ld+json">'+json.dumps({'@type':'JobPosting','title':title,'hiringOrganization':{'name':'Example'},'description':'Build data systems with Python and maintain production services. '*10,'jobLocation':{'address':{'addressLocality':location}}})+'</script>'

async def reader(url,**kw):
 return url,LISTING if url==BOARD else posting('Data Engineer' if url.endswith('two') else 'Software Engineer')

@pytest.mark.asyncio
async def test_generate_validate_persist_and_execute_without_queueing(store,monkeypatch):
 monkeypatch.setattr(gr,'read',reader)
 store.set('preferences',{'paused':True})
 controls={k:store.get(k) for k in ('preferences','application_drain')}
 sid=await gr.maintain(store,'Example',BOARD,controls=controls,maintenance=True)
 source=store.one('SELECT * FROM source WHERE id=?',(sid,))
 assert source['kind']=='generated'
 program=json.loads(source['locator']);assert 'def read_page' in program['code'] and len(program['tests']['sample_urls'])==2
 assert len(await gr.fetch_jobs(source))==2
 assert not store.rows('SELECT * FROM job') and not store.rows('SELECT * FROM run')
 assert list((store.root/'evidence'/'generated-readers').glob('*.json'))
 assert store.get('preferences')['paused']


def test_generated_code_cannot_be_modified_or_follow_external_links():
 program=gr.propose(BOARD,LISTING)
 assert len(gr.execute(program,LISTING,BOARD))==2
 assert not gr.execute(program,'<a href="https://other.example/opportunities/one">Software Engineer</a>',BOARD)
 for code in ('import os','def read_page(html,url): return __import__("os")',program['code']+'\nprint(1)'):
  changed=copy.deepcopy(program);changed['code']=code
  with pytest.raises(ValueError):gr.execute(changed,LISTING,BOARD)

@pytest.mark.asyncio
async def test_bad_location_stops_after_first_attempt(store,monkeypatch):
 async def missing(url,**kw):return url,LISTING if url==BOARD else posting(location='')
 monkeypatch.setattr(gr,'read',missing)
 controls={k:store.get(k) for k in ('preferences','application_drain')}
 for attempt in range(1):
  assert await gr.maintain(store,'Example',BOARD,controls=controls,maintenance=True) is None
  row=store.one("SELECT key,value FROM setting WHERE key LIKE 'reader_attempt:%'")
  status=json.loads(row['value']);assert status['attempts']==attempt+1
  if attempt<2:status['next_attempt']=0;store.set(row['key'],status)
 assert status['state']=='unavailable'
 evidence=json.loads((store.root/status['artifact']).read_text());assert 'location' in evidence['error']
 probe=AsyncMock();monkeypatch.setattr(gr,'build',probe)
 assert await gr.maintain(store,'Example',BOARD,controls=controls,maintenance=True) is None
 probe.assert_not_called();assert not store.rows('SELECT * FROM source')

@pytest.mark.asyncio
async def test_paused_or_disabled_source_is_not_repaired(store,monkeypatch):
 build=AsyncMock();monkeypatch.setattr(gr,'build',build)
 store.set('preferences',{'paused':True})
 controls={k:store.get(k) for k in ('preferences','application_drain')}
 await gr.maintain(store,'Example',BOARD,controls=controls)
 build.assert_not_called()
 monkeypatch.setattr(gr,'read',reader);monkeypatch.setattr(gr,'build',build)
 build.return_value=gr.propose(BOARD,LISTING)
 store.execute("INSERT INTO source(id,name,kind,locator,enabled) VALUES('disabled','Example','generated','{}',0)")
 assert await gr.maintain(store,'Example',BOARD,controls=controls,maintenance=True,source_id='disabled') is None
 assert store.one('SELECT locator FROM source')['locator']=='{}'

@pytest.mark.asyncio
async def test_timeout_records_failure_and_preserves_previous_version(store,monkeypatch):
 monkeypatch.setattr(gr,'build',AsyncMock(side_effect=TimeoutError()))
 store.execute("INSERT INTO source(id,name,kind,locator,enabled) VALUES('old','Example','generated','{}',1)")
 controls={k:store.get(k) for k in ('preferences','application_drain')}
 assert await gr.maintain(store,'Example',BOARD,controls=controls,maintenance=True,source_id='old') is None
 assert store.one('SELECT locator FROM source')['locator']=='{}'
 assert 'TimeoutError' in next((store.root/'evidence'/'generated-readers').glob('*.json')).read_text()


def test_all_offices_and_remote_restrictions_are_preserved():
 from app.discovery import parse_job_page
 node={'@type':'JobPosting','title':'Software Engineer','jobLocationType':'TELECOMMUTE','jobLocation':[{'address':{'addressLocality':'Boston','addressRegion':'MA'}},{'address':{'addressLocality':'Washington','addressRegion':'DC'}}],'applicantLocationRequirements':[{'name':'United States'},{'name':'Canada'}]}
 job=parse_job_page(BOARD,'<script type="application/ld+json">'+json.dumps(node)+'</script>')
 assert job['location']=='Remote · Boston, MA · Washington, DC · Applicants: United States · Applicants: Canada'


def test_company_checks_stop_after_first_unresolved_attempt(store):
 from app import company_boards as cb
 store.set('preferences',{'paused':False});store.upsert_job({'company':'Example'})
 for i in range(1):cb.record(store,'Example','needs_adapter',reason='No complete public board')
 prior=store.get('company_board_checks');prior['example']['next_check']=0;store.set('company_board_checks',prior)
 cb.schedule(store)
 assert not store.rows("SELECT * FROM run WHERE kind='company_board'")


@pytest.mark.asyncio
async def test_cancellation_keeps_attempt_and_evidence(store,monkeypatch):
 started=asyncio.Event()
 async def slow(*args):started.set();await asyncio.Event().wait()
 monkeypatch.setattr(gr,'build',slow)
 controls={k:store.get(k) for k in ('preferences','application_drain')}
 task=asyncio.create_task(gr.maintain(store,'Example',BOARD,controls=controls,maintenance=True))
 await started.wait();task.cancel()
 with pytest.raises(asyncio.CancelledError):await task
 record=json.loads(store.one("SELECT value FROM setting WHERE key LIKE 'reader_attempt:%'")['value'])
 assert record['attempts']==1 and record['state']=='interrupted'
 assert 'interrupted' in (store.root/record['artifact']).read_text()


@pytest.mark.asyncio
async def test_exhausted_reader_is_not_scraped_again(store,monkeypatch):
 from app import discovery
 from app.store import dump,now
 store.set('preferences',{'paused':False});store.set('source_expansion_at',now())
 program=gr.propose(BOARD,LISTING)
 store.execute("INSERT INTO source(id,name,kind,locator,enabled) VALUES('old','Example','generated',?,1)",(dump(program),))
 store.set(gr.attempt_key('Example',BOARD),{'attempts':3,'state':'exhausted'})
 probe=AsyncMock();monkeypatch.setattr(discovery,'fetch_source',probe)
 assert await discovery.scan(store)==0
 probe.assert_not_called()
 assert store.one('SELECT enabled FROM source')['enabled']==1


@pytest.mark.asyncio
async def test_old_missing_result_blocks_already_queued_checks(store,monkeypatch):
 from app import company_boards as cb
 store.set('preferences',{'paused':False})
 store.set('company_board_checks',{'example':{'state':'not_found','auto_stopped':False,'attempts':1}})
 probe=AsyncMock();monkeypatch.setattr(cb,'_discover',probe)
 result=await cb.discover(store,'Example')
 assert result['state']=='not_found'
 probe.assert_not_called()


def test_reader_supports_accessible_labels_and_unambiguous_cards():
 html = '<a href="/jobs/a" aria-label="Data Engineer">Apply</a><article><h3>Software Engineer</h3><a href="/jobs/b">View role</a></article>'
 program = gr.propose(BOARD, html)
 assert gr.execute(program, html, BOARD) == ['https://example.org/jobs/a', 'https://example.org/jobs/b']


def test_reader_rejects_ambiguous_cards_and_credential_urls():
 html = '<article><h3>Data Engineer</h3><a href="/jobs/a">Apply</a><a href="/jobs/b">Apply</a></article><a href="https://user:pass@example.org/jobs/c">Data Engineer</a>'
 with pytest.raises(ValueError):
  gr.propose(BOARD, html)


@pytest.mark.asyncio
async def test_navigation_only_listing_gets_one_rendered_fallback(monkeypatch):
 calls = []
 async def render(url, **kwargs):
  calls.append((url, kwargs))
  if url == BOARD and not kwargs.get('browser') and len(calls) == 1:
   return url, '<a href="/careers">Careers</a>'
  return await reader(url, **kwargs)
 monkeypatch.setattr(gr, 'read', render)
 program = await gr.build('Example', BOARD)
 assert len(program['tests']['sample_urls']) == 2
 assert sum(kwargs.get('browser', False) for _, kwargs in calls) == 1


def test_reader_extracts_jobposting_itemlist_without_anchor_tags():
 html='<script type="application/ld+json">'+json.dumps({'@type':'ItemList','itemListElement':[
  {'@type':'ListItem','item':{'@type':'JobPosting','title':'Data Engineer','url':'/opportunities/one'}},
  {'@type':'ListItem','item':{'@type':'JobPosting','title':'Software Engineer','url':'/opportunities/two'}},
  {'@type':'ListItem','item':{'@type':'JobPosting','title':'Software Engineer','url':'https://other.example/opportunities/three'}},
 ]})+'</script>'
 program=gr.propose(BOARD,html)
 assert gr.execute(program,html,BOARD)==['https://example.org/opportunities/two','https://example.org/opportunities/one']


def test_reader_supports_explicit_data_urls_and_accessible_labels():
 html='<h3 id="role-one">Data Engineer</h3><button data-job-url="/opportunities/one" aria-labelledby="role-one">Apply</button><article><h3>Software Engineer</h3><button data-href="/opportunities/two">View role</button></article>'
 program=gr.propose(BOARD,html)
 assert len(gr.execute(program,html,BOARD))==2


def test_malformed_role_link_does_not_hide_valid_jobs():
 html='<a href="https://[invalid">Data Engineer</a>'+LISTING
 program=gr.propose(BOARD,html)
 assert len(gr.execute(program,html,BOARD))==2


@pytest.mark.asyncio
async def test_reader_detail_uses_explicit_visible_job_location(monkeypatch):
 async def visible(url,**kwargs):
  return url,'<main><h1>Data Engineer</h1><div data-testid="job-location">Boston, MA</div><p>'+('Build Python data pipelines. '*20)+'</p></main>'
 monkeypatch.setattr(gr,'read',visible)
 job=await gr.detail('https://example.org/opportunities/one','Example')
 assert job['location']=='Boston, MA'
 assert job['provenance']['location']=='html.job_location'


def test_nested_job_card_excludes_navigation_and_ambiguous_cards():
 html='''<nav><a href="/products/engineering">Software Engineering</a></nav>
 <main><section><div><h4>Data Engineer</h4><span>Remote</span></div>
 <div><a href="/opportunities/data">Read Full Description</a></div></section>
 <section><div><h4>Software Engineer</h4></div><div><a href="/opportunities/one">Read</a><a href="/opportunities/two">Read</a></div></section></main>'''
 program=gr.propose(BOARD,html)
 assert gr.execute(program,html,BOARD)==['https://example.org/opportunities/data']


@pytest.mark.asyncio
async def test_flat_html_career_files_validate_without_root_wildcard(monkeypatch):
 listing='<a href="/careers-data-engineer.html">Data Engineer</a><a href="/careers-software-engineer.html">Software Engineer</a>'
 async def flat_reader(url,**kwargs):return url,listing if url==BOARD else posting()
 monkeypatch.setattr(gr,'read',flat_reader)
 program=await gr.build('Example',BOARD)
 assert program['rules']==[{'host':'example.org','prefix':'/careers-'}]
 assert len(program['tests']['sample_urls'])==2
 assert not gr.execute(program,'<a href="/products-engineer.html">Software Engineer</a>',BOARD)
 assert not gr.execute(program,listing.replace('href="/','href="https://other.example/'),BOARD)


@pytest.mark.asyncio
async def test_published_remote_job_metadata_is_location_evidence_without_inventing_country(monkeypatch):
 async def remote(url,**kwargs):return url,'<article><header class="job__header"><h1>Data Engineer</h1><p class="job__meta">Fully remote · $90–120k/yr · 2 yrs experience</p></header><p>'+('Build Python data pipelines. '*20)+'</p></article>'
 monkeypatch.setattr(gr,'read',remote)
 job=await gr.detail('https://example.org/opportunities/one','Example')
 assert job['location']=='Fully remote'
 assert job['provenance']['location']=='html.job_location'


def test_remote_in_unrelated_body_text_is_not_job_location():
 from app.posting_page import visible_job_location
 from bs4 import BeautifulSoup
 html='<article><h1>Data Engineer</h1><p>Our customers have fully remote teams.</p><footer><p class="job__meta">Fully remote</p></footer></article>'
 assert visible_job_location(BeautifulSoup(html,'html.parser'))==''

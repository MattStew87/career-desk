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


def test_generated_code_cannot_be_modified_or_follow_external_links():
 program=gr.propose(BOARD,LISTING)
 assert len(gr.execute(program,LISTING,BOARD))==2
 assert not gr.execute(program,'<a href="https://other.example/opportunities/one">Software Engineer</a>',BOARD)
 for code in ('import os','def read_page(html,url): return __import__("os")',program['code']+'\nprint(1)'):
  changed=copy.deepcopy(program);changed['code']=code
  with pytest.raises(ValueError):gr.execute(changed,LISTING,BOARD)


def test_all_offices_and_remote_restrictions_are_preserved():
 from app.discovery import parse_job_page
 node={'@type':'JobPosting','title':'Software Engineer','jobLocationType':'TELECOMMUTE','jobLocation':[{'address':{'addressLocality':'Boston','addressRegion':'MA'}},{'address':{'addressLocality':'Washington','addressRegion':'DC'}}],'applicantLocationRequirements':[{'name':'United States'},{'name':'Canada'}]}
 job=parse_job_page(BOARD,'<script type="application/ld+json">'+json.dumps(node)+'</script>')
 assert job['location']=='Remote · Boston, MA · Washington, DC · Applicants: United States · Applicants: Canada'


@pytest.mark.asyncio
async def test_exhausted_reader_is_not_scraped_again(store,monkeypatch):
 from app import discovery
 from app.store import dump,now
 store.set('preferences',{'paused':False});
 program=gr.propose(BOARD,LISTING)
 store.execute("INSERT INTO source(id,name,kind,locator,enabled) VALUES('old','Example','generated',?,1)",(dump(program),))
 store.set(gr.attempt_key('Example',BOARD),{'attempts':3,'state':'exhausted'})
 probe=AsyncMock();monkeypatch.setattr(discovery,'fetch_source',probe)
 assert await discovery.scan(store)==0
 probe.assert_not_called()
 assert store.one('SELECT enabled FROM source')['enabled']==1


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

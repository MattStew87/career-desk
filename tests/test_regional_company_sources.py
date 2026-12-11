import json
from unittest.mock import AsyncMock
import httpx
import pytest
from test_core import store
from app import company_boards as cb,regional_boards as rb,discovery


def test_hatchpad_keeps_real_employer_and_requirements():
 html='''<h1 class="entry-title">Data Engineer</h1><div class="job-page-quick-hits"><h2>Example</h2></div><p class="job-title-mobile">📍 Hybrid 🏢 Washington, DC</p><div class="et_pb_text_inner">Job Description '''+'Build pipelines. '*20+'''</div><div class="et_pb_text_inner">Requirements: active clearance required.</div><a href="https://jobs.lever.co/hatchit/abc/apply">Apply now</a>'''
 j=rb.parse('https://www.myhatchpad.com/job/example',html)
 assert j['company']=='Example' and 'Washington' in j['location']
 assert 'active clearance' in j['description'] and j['external_key']=='lever:abc'


def test_builtin_keeps_dc_when_not_first_office_and_no_invented_apply_url():
 n={'@type':'JobPosting','title':'Data Engineer','hiringOrganization':{'name':'Example'},'description':'Build data services. '*20,'jobLocation':[{'address':{'addressLocality':'Boston'}},{'address':{'addressLocality':'Washington','addressRegion':'DC'}}]}
 html='<script type="application/ld+json">'+json.dumps({'@graph':[n]})+'</script>'
 j=rb.parse('https://builtin.com/job/example/123',html)
 assert 'Washington, DC' in j['location'] and j['apply_url']==j['url']
 html+='<template><a href="/job/example/123?handler=ApplyRedirect">Apply</a></template>'
 assert 'ApplyRedirect' in rb.parse(j['url'],html)['apply_url']


def test_listing_ignores_mail_and_other_hosts():
 html='<a href="mailto:info@example.org">Email</a><a href="https://evil.example/job/x">Software Engineer</a><a href="/job/example">Software Engineer</a>'
 assert rb.links('https://builtin.com/jobs/washington-dc',html)==['https://builtin.com/job/example']


@pytest.mark.asyncio
async def test_explicit_maintenance_adds_feed_without_unpausing(store,monkeypatch):
 store.set('preferences',{'paused':True});store.set('application_drain',{'enabled':True,'completed_at':123})
 store.upsert_job({'company':'Example','url':'https://jobs.ashbyhq.com/example/123'})
 monkeypatch.setattr(discovery,'fetch_source',AsyncMock(return_value=[{'title':'Engineer'}]))
 result=await cb.discover(store,'Example',maintenance=True)
 assert result['state']=='found' and store.one('SELECT locator FROM source')['locator']=='example'
 assert store.get('preferences')['paused'] and store.get('application_drain')['completed_at']==123
 assert not store.rows('SELECT * FROM run')


@pytest.mark.asyncio
async def test_aggregator_and_recruiter_are_not_employer_sources(store,monkeypatch):
 store.upsert_job({'company':'Example','url':'https://www.myhatchpad.com/job/example','apply_url':'https://jobs.lever.co/hatchit/abc/apply'})
 response=httpx.Response(200,text='<rss/>',request=httpx.Request('GET','https://www.bing.com/search'))
 monkeypatch.setattr(cb,'fetch',AsyncMock(return_value=response))
 monkeypatch.setattr(cb,'read',AsyncMock(return_value=('https://jobs.lever.co/hatchit/abc/apply','<html/>')))
 probe=AsyncMock();monkeypatch.setattr(discovery,'fetch_source',probe)
 await cb.discover(store,'Example',maintenance=True)
 assert not store.rows('SELECT * FROM source');probe.assert_not_awaited()


@pytest.mark.asyncio
async def test_disabled_source_and_normalized_name_prevent_duplicate(store,monkeypatch):
 store.execute("INSERT INTO source(id,kind,name,locator,enabled) VALUES('s','ashby','Example Labs','example',0)")
 monkeypatch.setattr(cb,'fetch',AsyncMock())
 result=await cb.discover(store,'Example Labs (YC W23)',maintenance=True)
 assert result['state']=='existing' and not store.one('SELECT enabled FROM source')['enabled']
 cb.fetch.assert_not_awaited()


@pytest.mark.asyncio
async def test_changed_controls_prevent_inflight_source_addition(store,monkeypatch):
 store.set('preferences',{'paused':False});store.upsert_job({'company':'Example','url':'https://jobs.ashbyhq.com/example/123'})
 async def probe(source):
  store.set('preferences',{'paused':True});return [{'title':'Engineer'}]
 monkeypatch.setattr(discovery,'fetch_source',probe)
 result=await cb.discover(store,'Example')
 assert result['state']=='retry' and not store.rows('SELECT * FROM source')


def test_cached_checks_and_ambiguous_names_do_not_repeat_work(store):
 store.set('preferences',{'paused':False});store.upsert_job({'company':'Example'})
 cb.record(store,'Example','not_found');cb.record(store,'Other','ambiguous')
 cb.schedule(store)
 assert not store.rows('SELECT * FROM run')
 assert len(store.get('company_board_checks'))==2
 assert not cb.company_name('Confidential startup')

@pytest.mark.parametrize('url,valid',[
 ('https://example.org/company/careers',True),('https://jobs.example.org/',True),
 ('https://example.org/careers/job/123',False),('https://example.org/careers/3',False),
 ('https://example.org/careers?pid=123',False),('https://example.org/careers/apply',False)])
def test_company_board_is_not_an_individual_posting(url,valid):
 assert cb.board_page(url)==valid

@pytest.mark.asyncio
async def test_shared_vc_feed_is_not_relabelled_as_one_employer(store,monkeypatch):
 store.upsert_job({'company':'Example','url':'https://jobs.ashbyhq.com/portfolio-vc/123'})
 response=httpx.Response(200,text='<rss/>',request=httpx.Request('GET','https://www.bing.com/search'))
 monkeypatch.setattr(cb,'fetch',AsyncMock(return_value=response))
 probe=AsyncMock();monkeypatch.setattr(discovery,'fetch_source',probe)
 await cb.discover(store,'Example',maintenance=True)
 assert not store.rows('SELECT * FROM source');probe.assert_not_awaited()

@pytest.mark.asyncio
async def test_browser_fallback_finds_embedded_official_feed(store,monkeypatch):
 store.upsert_job({'company':'Example','url':'https://example.org/careers'})
 monkeypatch.setattr(cb,'fetch',AsyncMock(side_effect=ValueError('HTTP blocked')))
 monkeypatch.setattr(cb,'read',AsyncMock(return_value=('https://example.org/careers','<title>Example careers</title><script>const board="https://jobs.ashbyhq.com/example"</script>')))
 monkeypatch.setattr(discovery,'fetch_source',AsyncMock(return_value=[{'title':'Software Engineer'}]))
 result=await cb.discover(store,'Example',maintenance=True)
 assert result['state']=='found'
 assert store.one('SELECT kind,locator FROM source')=={'kind':'ashby','locator':'example'}


@pytest.mark.asyncio
async def test_unrelated_link_in_lead_cannot_register_other_company(store,monkeypatch):
 store.execute('INSERT INTO company_lead(id,name,source,url,details,state,created_at) VALUES(?,?,?,?,?,?,?)',('lead','Example','hn','https://news.ycombinator.com',json.dumps({'links':['https://jobs.ashbyhq.com/othercompany']}),'new',1))
 monkeypatch.setattr(cb,'fetch',AsyncMock(return_value=httpx.Response(200,text='<rss/>',request=httpx.Request('GET','https://www.bing.com'))))
 probe=AsyncMock();monkeypatch.setattr(discovery,'fetch_source',probe)
 await cb.discover(store,'Example',maintenance=True)
 assert not store.rows('SELECT * FROM source');probe.assert_not_awaited()

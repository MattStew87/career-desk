import pytest
from app import discovery
from test_core import store

def test_prior_receipt_preserved(store):
    old,_=store.upsert_job(dict(url='https://primeintellect.one/careers/123',status='applied'))
    assert store.upsert_job(dict(url='https://jobs.ashbyhq.com/PrimeIntellect/123',external_key='ashby:123'))==(old,False)
    assert store.job(old)['status']=='applied'
    assert ('ashby','Cribl','cribl') in discovery.SEED_SOURCES


@pytest.mark.asyncio
async def test_registered_feed_failure_never_expands_from_saved_employer_links(store,monkeypatch):
    from unittest.mock import AsyncMock
    import httpx
    store.set('preferences',{'paused':False})
    store.execute("INSERT INTO source(id,name,kind,locator) VALUES('one','Example','ashby','example')")
    store.upsert_job({'company':'Another','status':'applied','url':'https://jobs.ashbyhq.com/another/role'})
    store.execute("INSERT INTO company_lead VALUES('lead','Saved','email','https://saved.example','{}','new',1)")
    before=store.rows('SELECT id,name,kind,locator,enabled FROM source')
    error=httpx.HTTPStatusError('Missing feed',request=httpx.Request('GET','https://api.ashbyhq.com/posting-api/job-board/example'),response=httpx.Response(404))
    fetch=AsyncMock(side_effect=error);monkeypatch.setattr(discovery,'fetch_source',fetch)
    await discovery.scan(store)
    assert store.rows('SELECT id,name,kind,locator,enabled FROM source')==before
    assert store.one('SELECT last_error FROM source')['last_error'].startswith('HTTP 404:')
    assert fetch.await_count==1
    assert not store.rows("SELECT * FROM run WHERE kind='company_board'")
    assert store.one('SELECT count(*) n FROM company_lead')['n']==1


@pytest.mark.asyncio
async def test_hn_company_only_comment_cannot_register_board_or_lead(store,monkeypatch):
    from app import early_discovery
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    store.set('preferences',{'paused':False})
    values=[{'submitted':[1]},{'id':1,'title':'Ask HN: Who is hiring?','kids':[2]},
            {'id':2,'text':'Example | Remote | Hiring<p><a href="https://jobs.ashbyhq.com/example">Careers</a>'}]
    fetch=AsyncMock(side_effect=[SimpleNamespace(json=lambda value=value:value) for value in values])
    monkeypatch.setattr(early_discovery,'fetch',fetch)
    importer=AsyncMock();monkeypatch.setattr(discovery,'import_url',importer)
    assert await early_discovery.hiring_comments(store)==0
    importer.assert_not_awaited()
    assert not store.rows('SELECT * FROM source')
    assert not store.rows('SELECT * FROM company_lead')


def test_recruiter_and_redirect_listings_do_not_become_employer_requisitions():
    import json
    from app.posting_page import employer_page
    for host in ('recruiterforge.com','www.adzuna.com'):
        url='https://'+host+'/job/352'
        node={'@type':'JobPosting','title':'Applied AI Engineer','hiringOrganization':{'name':'Example'},'description':'Build services. '*30,'identifier':{'value':'352'}}
        job=discovery.parse_job_page(url,'<script type="application/ld+json">'+json.dumps(node)+'</script>')
        assert not employer_page(url)
        assert job['external_key']==url

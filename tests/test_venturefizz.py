import json
from unittest.mock import AsyncMock
import pytest
from app import venturefizz as vf, discovery


def posting(address='Boston, MA', apply='https://boards.greenhouse.io/example/jobs/123456'):
    node={'@type':'JobPosting','title':'Software Engineer','hiringOrganization':{'name':'Example'},'description':'Build Python data services. '*12,'jobLocation':{'address':address}}
    return '<script type="application/ld+json">'+json.dumps(node)+'</script><a class="btn-apply-job-external" href="'+apply+'">Apply Now</a>'


@pytest.mark.parametrize('address,expected',[('Remote','Remote'),({'addressLocality':'Boston','addressRegion':'MA'},'Boston, MA')])
def test_preserves_employer_location_and_deduplicates_ats(address,expected):
    j=vf.parse('https://venturefizz.com/job/example-engineer',posting(address))
    assert j['company']=='Example' and j['location']==expected
    assert j['external_key']=='greenhouse:123456'
    assert j['apply_url']=='https://boards.greenhouse.io/example/jobs/123456'
    assert j['url'].startswith('https://venturefizz.com/job/')


@pytest.mark.parametrize('html',['<h1>Gateway time-out</h1>',posting(apply='javascript:void(0)'),posting(apply='https://venturefizz.com/login')])
def test_rejects_error_pages_and_invalid_application_links(html):
    with pytest.raises(ValueError):vf.parse('https://venturefizz.com/job/example-engineer',html)


def test_job_links_only_no_cross_host_or_category_pages():
    html=''.join('<h2 class="job-title"><a href="'+u+'">Software Engineer</a></h2>' for u in ['/job/example','/job/example','https://other.example/job/123','/job-category/software'])
    assert vf.links(html)==['https://venturefizz.com/job/example']


@pytest.mark.asyncio
async def test_careers_source_uses_browser_adapter(monkeypatch):
    probe=AsyncMock(return_value=[vf.parse('https://venturefizz.com/job/example',posting())])
    monkeypatch.setattr(vf,'fetch_jobs',probe)
    jobs=await discovery.fetch_source({'kind':'careers','name':'VentureFizz','locator':vf.BOARD})
    assert jobs[0]['company']=='Example' and jobs[0]['source']=='careers:'+vf.BOARD
    probe.assert_awaited_once()

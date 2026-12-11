from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from app import saic, discovery
from test_core import store


def row(number):
    return {'Id': str(number), 'Title': 'AI Engineer', 'ExternalDescriptionStr': '<p>Build AI agents.</p>',
            'ExternalQualificationsStr': '<p>Two years of Python experience.</p>',
            'ExternalResponsibilitiesStr': '<p>Maintain production pipelines.</p>',
            'WorkplaceType': 'Hybrid', 'PrimaryLocation': 'Washington, DC, United States',
            'secondaryLocations': [{'Name': 'Boston, MA, United States'}],
            'requisitionFlexFields': [{'Prompt': 'Minimum Clearance Required', 'Value': 'Secret'}]}


@pytest.mark.asyncio
async def test_saic_public_feed_paginates_and_preserves_requirements(monkeypatch, store):
    offsets=[]
    async def fetch(url, **kwargs):
        assert url.startswith(saic.API)
        query=parse_qs(urlsplit(url).query);finder=query['finder'][0]
        if 'findReqs;' in finder:
            offset=int(finder.split('offset=')[1].split(',')[0]);offsets.append(offset)
            data={'items':[{'Offset':offset,'TotalJobsCount':3,
                'requisitionList':[{'Id':str(i)} for i in range(offset+1,min(offset+3,4))]}]}
        else:
            assert query['expand']==['all']
            ids=finder.split('Id=')[1].split(',')[0].split(' or ')
            data={'items':[row(i) for i in reversed(ids)],'hasMore':False}
        return httpx.Response(200,json=data)
    monkeypatch.setattr(saic,'fetch',fetch)
    jobs=await discovery.fetch_source({'kind':'careers','locator':'https://jobs.saic.com/search/jobs?q=','name':'SAIC'})
    assert offsets==[0,2] and len(jobs)==3
    job=jobs[0]
    assert 'Two years' in job['description'] and 'Minimum Clearance Required: Secret' in job['description']
    assert 'Maintain production' in job['description'] and 'Boston, MA' in job['location']
    assert job['location'].startswith('Hybrid')
    assert job['external_key']==discovery.job_key(job['url']+'/apply?src=LinkedIn')
    jid,created=store.upsert_job(job)
    assert created
    imported=await discovery.import_url(job['url']+'/apply')
    assert store.upsert_job(imported)==(jid,False)


@pytest.mark.asyncio
@pytest.mark.parametrize('bad',['repeated','empty','malformed','truncated_detail','missing_detail'])
async def test_saic_does_not_report_partial_feed_as_success(monkeypatch,bad):
    async def request(endpoint,**params):
        if endpoint.endswith('Details'):
            return {'items':[] if bad=='missing_detail' else [row(1)],'hasMore':bad=='truncated_detail'}
        if bad=='malformed':return {'items':[]}
        offset=int(params['finder'].split('offset=')[1].split(',')[0])
        return {'items':[{'Offset':offset,'TotalJobsCount':2 if bad in ('empty','repeated') else 1,
                         'requisitionList':[] if bad=='empty' else [{'Id':'1'}]}]}
    monkeypatch.setattr(saic,'request',request)
    with pytest.raises(ValueError):await saic.fetch_jobs()


def test_saic_routes_are_scoped_to_verified_employer():
    assert saic.is_board('https://jobs.saic.com/search/jobs?q=')
    assert saic.is_board(saic.BOARD+'/jobs')
    assert not saic.is_board('https://other.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX/jobs')
    assert saic.job_number(saic.BOARD+'/job/123/apply')=='123'
    assert saic.job_number(saic.BOARD+'/job/123/injected') is None


@pytest.mark.parametrize('requirements',[
    'Bachelors and 12 years or more experience; Masters and 7 years related experience.',
    'Bachelors and nine (9) years or more experience; Masters and seven (7) years or more experience.',
    'Bachelor’s and five (5)+ years of experience; additional six (6) years accepted in lieu of degree.',
])
def test_saic_senior_experience_does_not_slip_through_discovery(requirements):
    from app.matching import hard_exclusion
    data=row(123);data['ExternalQualificationsStr']='<p>Required Qualifications</p><p>'+requirements+'</p>'
    assert hard_exclusion(saic.posting(data),{})


@pytest.mark.asyncio
async def test_saic_accepts_published_talent_requisition_numbers(monkeypatch):
    async def request(endpoint, **params):
        assert params['finder']=='ById;Id=T2507716,siteNumber=CX'
        return {'items':[row('T2507716')], 'hasMore':False}
    monkeypatch.setattr(saic,'request',request)
    job=(await saic.details(['T2507716']))[0]
    assert saic.job_number(job['url'])=='T2507716'
    assert discovery.job_key(job['url'])==saic.key('T2507716')

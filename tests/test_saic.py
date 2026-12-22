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
@pytest.mark.parametrize('bad',['repeated','empty','malformed','truncated_detail','missing_detail',
                                'changed_total','duplicate_detail','overrun'])
async def test_saic_does_not_report_partial_feed_as_success(monkeypatch,bad):
    async def request(endpoint,**params):
        if endpoint.endswith('Details'):
            assert bad not in ('changed_total','overrun')
            if bad=='duplicate_detail':return {'items':[row(1),row(1)]}
            return {'items':[] if bad=='missing_detail' else [row(1)],'hasMore':bad=='truncated_detail'}
        if bad=='malformed':return {'items':[]}
        offset=int(params['finder'].split('offset=')[1].split(',')[0])
        if bad=='changed_total':
            return {'items':[{'Offset':offset,'TotalJobsCount':3-offset,'requisitionList':[{'Id':str(offset+1)}]}]}
        if bad=='overrun':return {'items':[{'Offset':0,'TotalJobsCount':0,'requisitionList':[{'Id':'1'}]}]}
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
    slug='https://jobs.saic.com/jobs/87654321-software-engineer'
    assert saic.is_posting(slug) and not saic.is_posting('https://other.example/jobs/87654321')
    assert saic.requisition({'url':slug}) is None
    assert saic.requisition({'url':slug,'description':'Job ID: 1234567'})=='1234567'
    assert saic.requisition({'title':'Engineer (Req # T1234567)'})=='T1234567'
    assert saic.requisition({'external_key':saic.key('1234567')})=='1234567'
    assert saic.requisition({'apply_url':saic.BOARD+'/job/1234567/apply?source=test'})=='1234567'


def test_saic_qualifications_only_is_a_real_posting_but_metadata_alone_is_not():
    data = {**row(1), 'ExternalDescriptionStr': None, 'ExternalResponsibilitiesStr': None,
            'ExternalPostedStartDate': '2026-05-01T10:00:00+00:00'}
    job = saic.posting(data)
    assert job['posted_at'] == data['ExternalPostedStartDate']
    assert 'Two years' in job['description'] and 'Minimum Clearance Required: Secret' in job['description']
    data['ExternalQualificationsStr'] = '<p> </p>'
    with pytest.raises(ValueError, match='incomplete posting'):
        saic.posting(data)


@pytest.mark.asyncio
async def test_saic_retries_only_the_missing_requisition_once(monkeypatch):
    calls = []
    async def request(endpoint, **params):
        calls.append(params['finder'])
        return {'items':[row(len(calls))]}
    monkeypatch.setattr(saic, 'request', request)
    jobs = await saic.details(['1', '2'])
    assert [saic.requisition(job) for job in jobs] == ['1', '2']
    assert calls == ['ById;Id=1 or 2,siteNumber=CX', 'ById;Id=2,siteNumber=CX']


@pytest.mark.asyncio
@pytest.mark.parametrize(('status', 'attempts'), [(503, 2), (403, 1), (429, 1)])
async def test_saic_request_retry_budget(monkeypatch, status, attempts):
    calls = []
    async def fetch(url, **kwargs):
        calls.append(url)
        httpx.Response(status, request=httpx.Request('GET', url)).raise_for_status()
    monkeypatch.setattr(saic, 'fetch', fetch)
    with pytest.raises(httpx.HTTPStatusError):
        await saic.fetch_jobs()
    assert len(calls) == attempts


@pytest.mark.asyncio
async def test_saic_failed_wave_stops_remaining_requests(monkeypatch):
    calls = []
    async def request(endpoint, **params):
        return {'items':[{'Offset':0, 'TotalJobsCount':200,
                          'requisitionList':[{'Id':i} for i in range(200)]}]}
    async def details(numbers):
        calls.append(numbers[0])
        raise ValueError('missing posting')
    monkeypatch.setattr(saic, 'request', request)
    monkeypatch.setattr(saic, 'details', details)
    with pytest.raises(ValueError, match='missing posting'):
        await saic.fetch_jobs()
    assert calls == ['0', '40', '80', '120']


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


@pytest.mark.asyncio
@pytest.mark.parametrize('stable',[True,False])
async def test_changed_count_restarts_once_without_mixing_pages(monkeypatch,stable):
    offsets=[]
    async def request(resource,**kwargs):
        offset=int(kwargs['finder'].split('offset=')[1].split(',')[0])
        offsets.append(offset)
        total=2 if not offset or stable and len(offsets)==4 else 3
        return {'items':[{'Offset':offset,'TotalJobsCount':total,'requisitionList':[{'Id':str(len(offsets))}]}]}
    async def details(numbers):
        return numbers
    monkeypatch.setattr(saic,'request',request)
    monkeypatch.setattr(saic,'details',details)
    if stable:
        assert await saic.fetch_jobs()==['3','4']
    else:
        with pytest.raises(ValueError,match='count changed'):
            await saic.fetch_jobs()
    assert offsets==[0,1,0,1]

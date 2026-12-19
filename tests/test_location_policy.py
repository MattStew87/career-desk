from types import SimpleNamespace
from unittest.mock import AsyncMock
import pytest
from app import matching,location_policy
from app.profile import Profile
from test_core import store
from test_workflow import fit_result

@pytest.mark.parametrize('location,allowed',[
 ('Boston, MA · Hybrid',True),('Boston, Massachusetts · On-site',True),
 ('Washington, DC · Hybrid',True),('Washington, District of Columbia',True),
 ('Washington D.C. On-site',True),('Boston, UK · Hybrid',False),
 ('Seattle, Washington · Hybrid',False),('Washington · On-site',False),
 ('Arlington, VA · Hybrid',True),('New York, NY · Hybrid',False),
 ('Massachusetts · Hybrid',False),('',False),
])
def test_explicit_office_cities_only(location,allowed):
 profile=Profile(nonremote_locations=list(location_policy.CITIES)).model_dump()
 job={'title':'AI Engineer','company':'Example','location':location,'description':'Our headquarters and customers are in Boston and Washington, DC.'}
 assert location_policy.allowed_office(job,profile)==allowed
 if 'Hybrid' in location or 'On-site' in location:
  assert bool(matching.hard_exclusion(job,profile))== (not allowed)

@pytest.mark.asyncio
@pytest.mark.parametrize('location,changes,expected',[
 ('Boston, MA · Hybrid',{'remote':'no'},'matched'),
 ('Washington, DC · On-site',{'remote':'no'},'matched'),
 ('Washington, DC',{'remote':'unclear'},'matched'),
 ('New York, NY',{'remote':'no'},'skipped'),
 ('Remote US',{},'matched'),
 ('',{'remote':'unclear'},'review'),
 ('Boston, MA',{'remote':'no','eligible_location':'no'},'skipped'),
 ('Boston, MA',{'remote':'no','full_time':'no'},'skipped'),
 ('Boston, MA',{'remote':'no','hours_compatible':'no'},'skipped'),
])
async def test_location_exception_preserves_other_application_gates(store,location,changes,expected):
 store.set('profile',Profile(nonremote_locations=list(location_policy.CITIES),apply_with_missing_terms=True).model_dump())
 jid,_=store.upsert_job({'title':'AI Engineer','company':'Example','location':location,'status':'discovered'})
 ai=SimpleNamespace(decide=AsyncMock(return_value=fit_result(**changes)))
 await matching.evaluate(store,ai,jid)
 assert store.job(jid)['status']==expected
 assert store.job(jid)['requirements']['remote']==changes.get('remote','yes')
 if expected=='matched':
  assert 'Remote option unclear' not in matching.review_blockers(store.job(jid)['fit'],store.get('profile'),SimpleNamespace(min_score=75),store.job(jid))


def test_remote_hybrid_onsite_priority_within_role():
 postings=[{'title':'AI Engineer','location':v} for v in ['Remote US','Hybrid · Boston, MA','On-site · Washington, DC']]
 scores=[matching.evaluation_priority(j) for j in postings]
 assert scores[0]<scores[1]<scores[2]
 with pytest.raises(ValueError):Profile(nonremote_locations=['New York, NY'])


def test_role_family_precedes_location_for_eligible_jobs():
 assert matching.evaluation_priority({'title':'Full Stack Engineer','location':'Remote US'}) > matching.evaluation_priority({'title':'AI Engineer','location':'Boston Hybrid'})
 assert matching.evaluation_priority({'title':'Full Stack Engineer','location':'Boston Hybrid'}) > matching.evaluation_priority({'title':'AI Engineer','location':'Boston On-site'})

@pytest.mark.parametrize('location,keep',[
 ('Toronto',False),('Remote · Milan',False),('Bengaluru, Karnataka',False),
 ('Remote · Stockholm',False),('Remote India',False),('Vancouver, WA',True),
 ('Boston, MA · Hybrid',True),('Arlington, VA · On-site',True),
 ('Bethesda, MD · Hybrid',True),('Somerville, MA · On-site',True),
 ('Palo Alto, CA · Hybrid',False),('Remote · United States',True),
 ('Toronto Canada, San Francisco, Remote in US, Remote in Canada',True),
 ('Toronto Hybrid, Remote in US',True),('Dublin, OH · Remote',True),
])
def test_discovery_scope(location,keep):
 profile=Profile(country='United States',nonremote_locations=list(location_policy.CITIES)).model_dump()
 job=dict(title='Data Engineer',company='Example',location=location,description='')
 assert bool(matching.hard_exclusion(job,profile))!=keep
 assert bool(location_policy.blocker(job,profile))!=keep


def test_country_filter_requires_known_home():
 job=dict(title='Data Engineer',location='Remote Canada')
 assert not location_policy.blocker(job,{})
 assert not location_policy.blocker(job,Profile().model_dump())


@pytest.mark.asyncio
async def test_research_location_before_import(store,monkeypatch):
 from app import discovery,job_import
 store.set('profile',Profile(country='United States').model_dump())
 url='https://example.org/jobs/123'
 monkeypatch.setattr(discovery,'import_url',AsyncMock(return_value=dict(title='AI Engineer',company='Example',location='Toronto',url=url)))
 assert await job_import.import_posting(store,None,dict(url=url,source='research')) is None
 assert not store.rows('SELECT * FROM job')
 assert store.one('SELECT state FROM research_listing')['state']=='location_excluded'


@pytest.mark.parametrize('location',['','N/A','Other','LOCATION','United States','US, Canada','Remote possible'])
def test_missing_or_broad_location_is_not_an_exclusion(location):
 profile=Profile(nonremote_locations=list(location_policy.CITIES)).model_dump()
 job=dict(title='Data Engineer',company='Example',location=location,description='')
 assert not matching.hard_exclusion(job,profile)
 assert location_policy.blocker(job,profile)==''
 assert location_policy.blocker(dict(job,description='You must relocate to Denver.'),profile)

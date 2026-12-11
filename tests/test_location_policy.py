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
 ('Arlington, VA · Hybrid',False),('New York, NY · Hybrid',False),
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
  assert 'Remote work eligibility is not established.' not in matching.review_blockers(store.job(jid)['fit'],store.get('profile'),SimpleNamespace(min_score=75),store.job(jid))


def test_remote_hybrid_onsite_priority_within_role():
 postings=[{'title':'AI Engineer','location':v} for v in ['Remote US','Hybrid · Boston, MA','On-site · Washington, DC']]
 scores=[matching.evaluation_priority(j) for j in postings]
 assert scores[0]<scores[1]<scores[2]
 with pytest.raises(ValueError):Profile(nonremote_locations=['New York, NY'])


def test_remote_preference_precedes_office_role_family_priority():
 assert matching.evaluation_priority({'title':'Full Stack Engineer','location':'Remote US'}) < matching.evaluation_priority({'title':'AI Engineer','location':'Boston Hybrid'})
 assert matching.evaluation_priority({'title':'Full Stack Engineer','location':'Boston Hybrid'}) < matching.evaluation_priority({'title':'AI Engineer','location':'Boston On-site'})

import copy
import pytest
from test_core import store
from app import batch_grading, matching
from app.profile import Profile


def fit_for(schema):
 result = {}
 for key, value in schema['properties'].items():
  kind = value['type']
  result[key] = [] if kind == 'array' else 90 if kind == 'number' else None if isinstance(kind, list) else value.get('enum', ['Not specified'])[0]
 result.update(score=90, decision='match', remote='yes', eligible_location='yes', full_time='yes',
               hours_compatible='yes', salary_min=None, salary_max=None, currency='USD', salary_period='year')
 return result


@pytest.mark.asyncio
async def test_batch_validates_every_fit_before_cache_and_reuses_gates(store):
 profile = Profile().model_dump()
 store.set('profile', profile)
 store.set('batch_grading_enabled', True)
 jobs = []
 for index in range(2):
  job_id, _ = store.upsert_job({'company': 'Example', 'title': 'Data Engineer',
   'url': f'https://example.org/jobs/{index}', 'description': 'Build Python pipelines.'})
  jobs.append(store.job(job_id))
 class Invalid:
  async def decide(self, purpose, prompt, payload, schema,**kwargs):
   fit = fit_for(schema['properties']['results']['items']['properties']['fit'])
   return {'results': [{'id': 0, 'fit': fit}, {'id': 1, 'fit': {}}]}
 with pytest.raises(ValueError):
  await batch_grading.grade_batch(store, Invalid(), jobs, profile)
 assert store.one('SELECT count(*) n FROM result_cache')['n'] == 0
 class Valid:
  async def decide(self, purpose, prompt, payload, schema,**kwargs):
   fit = fit_for(schema['properties']['results']['items']['properties']['fit'])
   fit['eligibility'] = [{'requirement': 'Python', 'posting_quote': 'Invented quote',
      'kind': 'essential', 'status': 'supported', 'candidate_sources': ['invented'], 'reason': 'Ready'}]
   return {'results': [{'id': i, 'fit': copy.deepcopy(fit)} for i in range(2)]}
 result = await batch_grading.grade_batch(store, Valid(), jobs, profile)
 assert all(fit['decision'] == 'review' and fit['eligibility'][0]['status'] == 'unknown' for fit in result)


@pytest.mark.asyncio
async def test_batch_is_disabled_without_explicit_setting(store):
 class Unused:
  async def decide(self, *args):
   raise AssertionError('No model call authorized')
 with pytest.raises(ValueError, match='disabled'):
  await batch_grading.grade_batch(store, Unused(), [], Profile().model_dump())


@pytest.mark.asyncio
async def test_grading_supplies_office_policy_without_waiving_residence(store):
 profile = Profile(nonremote_locations=['Washington, DC']).model_dump()
 job_id, _ = store.upsert_job({'company': 'Example', 'title': 'Data Engineer',
  'location': 'Silver Spring, MD', 'description': 'Build Python pipelines. Must reside in Maryland.'})
 job = store.job(job_id)
 class Probe:
  async def decide(self, purpose, prompt, context, schema, job_id=None):
   assert context['office_city_allowed'] is True
   assert 'Independently verify required residence' in prompt
   result = fit_for(schema)
   result['eligible_location'] = 'unclear'
   return result
 result = await matching.grade(store, Probe(), job, profile, defer_networking=True)
 assert result['decision'] == 'review' and result['eligible_location'] == 'unclear'


@pytest.mark.asyncio
async def test_batch_reuses_cached_jobs_without_repeating_model_calls(store):
 profile=Profile().model_dump()
 store.set('profile',profile);store.set('batch_grading_enabled',True)
 jobs=[]
 for index in range(2):
  jid,_=store.upsert_job({'company':'Example','title':'Data Engineer','url':f'https://example.org/cached/{index}','description':'Build pipelines.'})
  jobs.append(store.job(jid))
 class Decisions:
  calls=0
  async def decide(self,purpose,prompt,payload,schema,job_id=None,**kwargs):
   self.calls+=1
   fit=fit_for(schema['properties']['results']['items']['properties']['fit'])
   return {'results':[{'id':entry['id'],'fit':copy.deepcopy(fit)} for entry in payload['jobs']]}
 ai=Decisions()
 first=await batch_grading.grade_batch(store,ai,jobs,profile)
 second=await batch_grading.grade_batch(store,ai,jobs,profile)
 assert ai.calls==1 and first==second


@pytest.mark.asyncio
async def test_batch_cannot_override_a_user_decision_made_in_flight(store):
 profile=Profile().model_dump();store.set('profile',profile);store.set('batch_grading_enabled',True)
 jid,_=store.upsert_job({'title':'Data Engineer','company':'Example','description':'Build pipelines.'})
 job=store.job(jid)
 class Changed:
  async def decide(self,purpose,prompt,payload,schema,**kwargs):
   store.update_job(jid,status='withdrawn')
   return {'results':[{'id':0,'fit':fit_for(schema['properties']['results']['items']['properties']['fit'])}]}
 assert await batch_grading.grade_batch(store,Changed(),[job],profile)==[None]
 assert store.job(jid)['status']=='withdrawn'


@pytest.mark.asyncio
async def test_evaluation_commit_cannot_overwrite_user_withdrawal_race(store,monkeypatch):
 profile=Profile().model_dump();store.set('profile',profile)
 jid,_=store.upsert_job({'title':'Data Engineer','company':'Example','description':'Build pipelines.','status':'discovered'})
 original=store.update_job
 raced=False
 def update(job_id,**fields):
  nonlocal raced
  if not raced and 'status' in fields:
   raced=True
   store.execute("UPDATE job SET status='withdrawn',updated_at=updated_at+1 WHERE id=?",(job_id,))
  return original(job_id,**fields)
 monkeypatch.setattr(store,'update_job',update)
 class Decisions:
  async def decide(self,purpose,prompt,context,schema,job_id=None):
   return fit_for(schema)
 await matching.evaluate(store,Decisions(),jid)
 assert store.job(jid)['status']=='withdrawn'
 assert not store.rows("SELECT * FROM event WHERE kind='evaluated'")

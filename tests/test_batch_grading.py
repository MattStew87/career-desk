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
  async def decide(self, purpose, prompt, payload, schema):
   fit = fit_for(schema['properties']['results']['items']['properties']['fit'])
   return {'results': [{'id': 0, 'fit': fit}, {'id': 1, 'fit': {}}]}
 with pytest.raises(ValueError):
  await batch_grading.grade_batch(store, Invalid(), jobs, profile)
 assert store.one('SELECT count(*) n FROM result_cache')['n'] == 0
 class Valid:
  async def decide(self, purpose, prompt, payload, schema):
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

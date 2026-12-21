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
 store.set('grading_decision_only_enabled',True)
 assert await batch_grading.grade_batch(store,ai,jobs,profile)==first
 assert ai.calls==2
 store.set('grading_decision_only_enabled',False)
 assert await batch_grading.grade_batch(store,ai,jobs,profile)==first
 assert ai.calls==2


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


@pytest.mark.asyncio
@pytest.mark.parametrize('city',['College Park, MD','Reston, VA'])
async def test_known_office_exception_corrects_model_attendance_conflict(store,city):
 profile=Profile(nonremote_locations=['Washington, DC'],apply_with_missing_terms=True).model_dump()
 quote=f'Work from our {city} office one day per week.'
 jid,_=store.upsert_job({'company':'Example','title':'Data Engineer','location':city,'description':quote+' Build Python data pipelines.'})
 class Probe:
  async def decide(self,purpose,prompt,context,schema,job_id=None):
   fit=fit_for(schema);fit.update(remote='no',eligible_location='no',decision='skip',summary='The office is outside the approved office areas.')
   fit['eligibility']=[{'requirement':'Weekly office attendance','posting_quote':quote,'kind':'essential','status':'conflict','candidate_sources':['profile.remote_only','profile.nonremote_locations'],'reason':'Outside the saved office areas.'}]
   return fit
 result=await matching.grade(store,Probe(),store.job(jid),profile,defer_networking=True)
 assert result['eligible_location']=='yes' and result['eligibility'][0]['status']=='supported'
 assert result['decision']=='review'
 request=await matching.prepare_grade(store,store.job(jid),profile,defer_networking=True)
 assert matching.finish_grade(store,copy.deepcopy(result),store.job(jid),profile,request)==result
 result['full_time']='no'
 assert matching.finish_grade(store,result,store.job(jid),profile,request)['decision']=='skip'


@pytest.mark.asyncio
async def test_office_exception_cannot_override_required_local_residence(store):
 profile=Profile(nonremote_locations=['Washington, DC']).model_dump()
 jid,_=store.upsert_job({'company':'Example','title':'Data Engineer','location':'Reston, VA','description':'Work from Reston weekly. Must currently reside in Virginia.'})
 class Probe:
  async def decide(self,purpose,prompt,context,schema,job_id=None):
   fit=fit_for(schema);fit.update(remote='no',eligible_location='unclear');return fit
 result=await matching.grade(store,Probe(),store.job(jid),profile,defer_networking=True)
 assert result['eligible_location']=='unclear' and result['decision']=='review'


@pytest.mark.asyncio
async def test_office_gate_can_quote_exact_published_location_field(store):
 profile=Profile(nonremote_locations=['Washington, DC'],apply_with_missing_terms=True).model_dump()
 location='College Park, MD (hybrid)'
 jid,_=store.upsert_job({'company':'Example','title':'Data Engineer','location':location,'description':'Build Python pipelines. Weekly office attendance.'})
 class Probe:
  async def decide(self,purpose,prompt,context,schema,job_id=None):
   fit=fit_for(schema);fit.update(remote='no',eligible_location='no')
   fit['eligibility']=[{'requirement':'College Park hybrid attendance','posting_quote':location,'kind':'essential','status':'conflict','candidate_sources':['profile.remote_only','profile.nonremote_locations'],'reason':'Outside the saved office areas.'}]
   return fit
 result=await matching.grade(store,Probe(),store.job(jid),profile,defer_networking=True)
 assert result['eligible_location']=='yes' and result['decision']=='match'


def test_alert_or_headquarters_location_does_not_grant_office_quote_permission():
 from app import location_policy
 profile=Profile(nonremote_locations=['Boston, MA']).model_dump()
 gate={'kind':'essential','requirement':'Office attendance','posting_quote':'Boston, MA','candidate_sources':['profile.remote_only','profile.nonremote_locations']}
 assert not location_policy.published_office_quote({'location':'Boston, MA','alert_fields':['location']},profile,gate)
 assert not location_policy.published_office_quote({'location':'New York, NY','description':'Headquarters in Boston, MA'},profile,gate)


def test_city_attendance_permission_does_not_prove_commute_radius():
 from app import location_policy
 profile=Profile(nonremote_locations=['Washington, DC']).model_dump()
 quote='Must commute within 45 minutes of the Reston office.'
 result={'eligible_location':'no','concerns':[], 'eligibility':[{'requirement':'45 minute office commute','posting_quote':quote,'kind':'essential','status':'unknown','candidate_sources':['profile.remote_only','profile.nonremote_locations'],'reason':'Commute unverified.'}]}
 location_policy.apply_office_permission({'location':'Reston, VA','description':quote},profile,result)
 assert result['eligible_location']=='no' and result['eligibility'][0]['status']=='unknown'


@pytest.mark.asyncio
async def test_experience_scopes_survive_unrelated_general_retrieval(store,monkeypatch):
 from app import answers,knowledge
 answers.save_clean(store,'How much professional production coding experience do you have and where?','Roughly two years of professional production coding at Example Works.')
 answers.save_clean(store,'How many years have you been coding overall?','Roughly seven years including personal and non-company coding, not seven professional years.')
 monkeypatch.setattr(knowledge,'search',lambda *args,**kwargs:{'evidence':[]})
 jid,_=store.upsert_job({'title':'Data Engineer','company':'Example','description':'Two years of backend development.'})
 request=await matching.prepare_grade(store,store.job(jid),Profile().model_dump(),defer_networking=True)
 facts=request.context['candidate_evidence']['evidence']
 assert len(facts)==2 and all(f['user_confirmed_duration'] for f in facts)
 assert any('seven' in f['text'] and 'not seven professional' in f['text'] for f in facts)
 assert sum(len(f['text']) for f in facts)<=7000


@pytest.mark.asyncio
async def test_unknown_core_role_proof_uses_approved_bank_and_is_idempotent(store,monkeypatch):
 from app import answers,knowledge
 answers.save_clean(store,'How much professional production coding experience and where?','Roughly two years of professional production coding at Example Works.')
 store.execute('INSERT INTO document(id,name,kind,path,text,sha256,created_at,email,approved,purpose) VALUES(?,?,?,?,?,?,?,?,?,?)',('proof-role','resume.pdf','pdf','documents/example.pdf','EXPERIENCE\nExample Works Apr 2025 – Nov 2026\nSoftware Engineer\nDeveloped Python services and SQL data pipelines.','proof',1,'',1,'resume'))
 monkeypatch.setattr(knowledge,'search',lambda *args,**kwargs:{'evidence':[]})
 profile=Profile(apply_with_missing_terms=True).model_dump();store.set('profile',profile)
 quote='Two years of Python development.'
 jid,_=store.upsert_job({'title':'Data Engineer','company':'Example','description':quote})
 job=store.job(jid);request=await matching.prepare_grade(store,job,profile,defer_networking=True)
 fit=fit_for(request.schema);fit['decision']='review'
 fit['eligibility']=[{'requirement':'Two years Python','posting_quote':quote,'kind':'level','status':'unknown','candidate_sources':[],'reason':'Duration unknown.'}]
 result=matching.finish_grade(store,fit,job,profile,request)
 assert result['eligibility'][0]['status']=='supported' and result['decision']=='review'
 assert any(s.startswith('resume:proof-role:') for s in result['eligibility'][0]['candidate_sources'])
 assert matching.finish_grade(store,copy.deepcopy(result),job,profile,request)==result
 fit['eligibility'][0].update(posting_quote='Two years warehouse SQL and Python.',status='unknown')
 job={**job,'description':'Two years warehouse SQL and Python.'}
 assert matching.finish_grade(store,fit,job,profile,request)['eligibility'][0]['status']=='unknown'

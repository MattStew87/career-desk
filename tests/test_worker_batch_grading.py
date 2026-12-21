import asyncio
import copy
from types import SimpleNamespace
import pytest
from test_core import store
from test_batch_grading import fit_for
from app.worker import Worker
from app.profile import Profile,Preferences
from app.discovery import ScanPaused


def setup(store,count=5):
 store.set('profile',Profile(apply_with_missing_terms=True).model_dump())
 store.set('preferences',Preferences(paused=False,daily_volume_uncapped=True).model_dump())
 store.set('batch_grading_enabled',True)
 ids=[]
 for index in range(count):
  jid,_=store.upsert_job({'title':'Data Engineer','company':'Example '+str(index),'url':f'https://example.org/batch/{index}','description':'Build Python data pipelines.','status':'discovered'})
  store.enqueue('evaluate',jid)
  ids.append(jid)
 return ids


class Decisions:
 def __init__(self):self.calls=[]
 async def decide(self,purpose,prompt,payload,schema,job_id=None,**kwargs):
  self.calls.append(payload)
  fit=fit_for(schema['properties']['results']['items']['properties']['fit'])
  if 'networking' in fit:fit['networking']={'interest':0,'experience':0,'company':0,'essential_gap':False,'reason':'Fixture evidence'}
  return {'results':[{'id':entry['id'],'fit':copy.deepcopy(fit)} for entry in payload['jobs']]}


@pytest.mark.asyncio
async def test_worker_claims_max_four_and_applies_independent_callbacks(store):
 ids=setup(store);ai=Decisions();worker=Worker(store,ai,None,None,None)
 first=store.claim(('evaluate',))
 await worker.perform(first);store.finish(first['id'])
 assert len(ai.calls)==1 and len(ai.calls[0]['jobs'])==4
 assert len(store.rows("SELECT id FROM run WHERE state='done'"))==4
 assert len(store.rows("SELECT id FROM run WHERE state='queued'"))==1
 assert sum(store.job(jid)['status']=='matched' for jid in ids)==4
 assert not worker.actives


@pytest.mark.asyncio
async def test_pause_during_batch_preserves_jobs_and_releases_extra_claims(store):
 ids=setup(store,count=4)
 class Paused(Decisions):
  async def decide(self,*args,**kwargs):
   result=await super().decide(*args,**kwargs)
   prefs=store.get('preferences');prefs['paused']=True;store.set('preferences',prefs)
   return result
 worker=Worker(store,Paused(),None,None,None)
 first=store.claim(('evaluate',))
 with pytest.raises(ScanPaused):await worker.perform(first)
 assert all(store.job(jid)['status']=='discovered' for jid in ids)
 assert not store.rows("SELECT id FROM run WHERE state='running' AND id!=?",(first['id'],))
 assert not worker.actives


@pytest.mark.asyncio
async def test_batch_failure_releases_every_extra_claim_and_retry_uses_single_path(store):
 ids=setup(store,count=4)
 class Invalid:
  async def decide(self,*args,**kwargs):return {'results':[]}
 worker=Worker(store,Invalid(),None,None,None)
 first=store.claim(('evaluate',))
 with pytest.raises(ValueError):await worker.perform(first)
 assert len(store.rows("SELECT id FROM run WHERE state='queued'"))==3
 assert not store.rows('SELECT * FROM result_cache')
 assert all(store.job(jid)['status']=='discovered' for jid in ids)


@pytest.mark.asyncio
async def test_failed_batch_and_single_retries_all_count_toward_total_tokens(store):
 from unittest.mock import AsyncMock
 from app.providers import AI
 import json
 ids=setup(store,count=4)
 prefs=store.get('preferences');prefs.update(provider='api_only',model_api='fixture');store.set('preferences',prefs)
 store.secret('openai_key','fixture')
 async def api(model,prompt,payload,schema,*args):
  if 'jobs' in payload:return {'results':[]},{'input_tokens':100,'output_tokens':20}
  fit=fit_for(schema)
  fit['networking']={'interest':0,'experience':0,'company':0,'essential_gap':False,'reason':'Fixture'}
  return fit,{'input_tokens':100,'output_tokens':20}
 ai=AI(store);ai.api=AsyncMock(side_effect=api);worker=Worker(store,ai,None,None,None)
 first=store.claim(('evaluate',))
 with pytest.raises(ValueError):await worker.perform(first)
 store.finish(first['id'],'queued')
 store.execute("UPDATE run SET available_at=0 WHERE kind='evaluate'")
 for _ in range(4):
  run=store.claim(('evaluate',));assert run['attempts']==1
  await worker.perform(run);store.finish(run['id'])
 assert ai.api.await_count==5
 assert store.one('SELECT sum(input_tokens+output_tokens) n FROM usage')['n']==600
 assert all(store.job(jid)['status']=='matched' for jid in ids)
 assert sum(json.loads(row['details'])['evaluations'] for row in store.rows('SELECT details FROM usage_detail'))==8


@pytest.mark.asyncio
async def test_session_phase_change_during_batch_preserves_jobs(store):
 ids=setup(store,count=4)
 store.execute("INSERT INTO daily_batch(id,day,state,started,profile_version) VALUES('phase','day','searching',1,1)")
 class Changed(Decisions):
  async def decide(self,*args,**kwargs):
   result=await super().decide(*args,**kwargs)
   store.execute("UPDATE daily_batch SET state='review' WHERE id='phase'")
   return result
 worker=Worker(store,Changed(),None,None,None)
 first=store.claim(('evaluate',))
 with pytest.raises(ScanPaused):await worker.perform(first)
 assert all(store.job(jid)['status']=='discovered' for jid in ids)
 assert not store.rows("SELECT id FROM run WHERE state='running' AND id!=?",(first['id'],))

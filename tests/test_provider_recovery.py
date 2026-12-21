import asyncio,json
from types import SimpleNamespace
from unittest.mock import AsyncMock
import pytest
from app.providers import CodexClient,ProviderCooldown,ProviderUnavailable,codex_error,provider_cooldown
from app.worker import Worker
from app import recovery,overnight
from app.store import now
from test_core import store


@pytest.mark.parametrize('error',[
 {'message':'exceeded retry limit, last status: 429 Too Many Requests'},
 {'message':'Selected model is at capacity. Please try a different model.'},
 {'message':'Request failed','codexErrorInfo':{'httpConnectionFailed':{'httpStatusCode':503}}},
 {'message':'Account is busy','codexErrorInfo':'usageLimitExceeded'},
])
def test_upstream_failure_cools_all_workers_without_consuming_jobs(store,error):
 first=codex_error(store,error)
 assert isinstance(first,ProviderCooldown)
 assert codex_error(store,error).retry_at==first.retry_at  # Simultaneous failures do not extend the wait.
 for i in range(5):
  jid,_=store.upsert_job({'company':str(i),'title':'Engineer','status':'matched'})
  store.enqueue('apply',jid)
 store.enqueue('evaluate',jid);store.enqueue('mail')
 assert store.claim(('apply',)) is None and store.claim(('evaluate',)) is None
 assert store.claim(('mail',))['kind']=='mail'
 assert all(r['attempts']==0 for r in store.rows("SELECT attempts FROM run WHERE kind='apply'"))


def test_auth_failure_is_not_treated_as_throttling(store):
 assert type(codex_error(store,{'message':'Unauthorized','codexErrorInfo':'unauthorized'})) is ProviderUnavailable
 assert not provider_cooldown(store)


@pytest.mark.asyncio
async def test_failed_codex_turn_persists_cooldown_and_does_not_start_next_thread(store,monkeypatch):
 client=CodexClient(store);monkeypatch.setattr(client,'status',AsyncMock(return_value={'connected':True}))
 calls=[]
 async def request(method,params):
  calls.append(method)
  if method=='thread/start':return {'thread':{'id':'one'}}
  if method=='turn/start':
   await client.notifications['one'].put({'method':'turn/completed','params':{'turn':{'status':'failed','error':{'message':'exceeded retry limit, last status: 429 Too Many Requests'}}}})
   return {'turn':{'id':'turn'}}
  return {}
 monkeypatch.setattr(client,'request',request)
 for _ in range(2):
  with pytest.raises(ProviderCooldown):await client.decide('fixture','',{}, {})
 assert calls.count('thread/start')==1 and calls.count('thread/archive')==1
 assert not client.notifications


def test_worker_defers_unsent_job_without_agent_issue_or_retry_penalty(store):
 jid,_=store.upsert_job({'company':'Example','title':'Engineer','status':'matched','fit':json.dumps({'decision':'match'})})
 overnight.activate(store);store.enqueue('apply',jid);run=store.claim(('apply',))
 worker=Worker(store,None,None,None,None)
 error=codex_error(store,{'message':'429 Too Many Requests'})
 worker.defer_provider(run,error)
 assert store.job(jid)['status']=='queued'
 assert store.one('SELECT attempts FROM run WHERE id=?',(run['id'],))['attempts']==0
 assert not store.rows('SELECT id FROM task')
 assert not overnight.finish_if_idle(store)
 # Once a send may have happened, throttling must never authorize another submit.
 store.update_job(jid,submission_state='pending',status='uncertain')
 worker.defer_provider(run,error)
 assert store.one('SELECT state FROM run WHERE id=?',(run['id'],))['state']=='waiting'
 assert store.job(jid)['submission_state']=='pending'


@pytest.mark.parametrize('message',['exceeded retry limit, last status: 429 Too Many Requests','Selected model is at capacity. Please try a different model.'])
def test_legacy_repair_retains_evidence_and_excludes_answers_and_uncertain_sends(store,message):
 ids=[]
 for i in range(3):
  jid,_=store.upsert_job({'company':str(i),'title':'Engineer','status':'needs_you'});ids.append(jid)
  store.task('browser','Agent needs attention',message,jid,details={'question':'Missing fact' if i==1 else ''})
 store.update_job(ids[2],submission_state='pending')
 assert recovery.recover_provider_failures(store)==ids[:1]
 assert store.one('SELECT count(*) n FROM task')['n']==3
 assert store.job(ids[1])['status']=='needs_you' and store.job(ids[2])['submission_state']=='pending'
 assert recovery.recover_provider_failures(store)==[]


def test_operator_repair_resumes_stranded_fresh_attempt_without_duplicate_run(store):
 jid,_=store.upsert_job({'company':'Example','title':'Engineer','status':'needs_you'})
 store.set('recovery:'+jid,{'fresh':True,'restarts':2})
 assert recovery.restart_after_repair(store,jid,'Posting repaired')
 assert not recovery.restart_after_repair(store,jid,'Posting repaired again')
 assert store.one("SELECT count(*) n FROM run WHERE job_id=? AND state='queued'",(jid,))['n']==1


@pytest.mark.asyncio
async def test_worker_recovers_from_shared_outage_without_user_intervention(store,monkeypatch):
 import app.providers as providers
 import app.store as store_module
 import app.worker as worker_module
 clock=[now()]
 for module in [providers,store_module,worker_module]:monkeypatch.setattr(module,'now',lambda:clock[0])
 store.set('preferences',{'paused':False,'daily_volume_uncapped':True})
 monkeypatch.setattr(worker_module,'readiness',lambda s:[{'ok':True}])
 ids=[]
 for company in ['One','Two']:
  jid,_=store.upsert_job({'company':company,'title':'Engineer','status':'matched'})
  ids.append(jid);store.enqueue('apply',jid)
 worker=Worker(store,None,SimpleNamespace(manual_active=lambda jid:False),None,None)
 calls=[];failed=asyncio.Event();complete=asyncio.Event()
 async def perform(run):
  calls.append(run['job_id'])
  if len(calls)==1:
   failed.set()
   raise codex_error(store,{'message':'exceeded retry limit, last status: 429 Too Many Requests'})
  store.update_job(run['job_id'],status='applied',submission_state='confirmed')
  if all(store.job(j)['status']=='applied' for j in ids):complete.set()
 monkeypatch.setattr(worker,'perform',perform)
 loops=[asyncio.create_task(worker.loop(('apply',))) for _ in range(2)]
 try:
  await asyncio.wait_for(failed.wait(),2);await asyncio.sleep(.05)
  assert len(calls)==1 and not store.rows('SELECT id FROM task')
  assert store.one("SELECT count(*) n FROM run WHERE state='queued'")['n']==2
  clock[0]+=61
  await asyncio.wait_for(complete.wait(),3)
  assert len(calls)==3 and not store.rows('SELECT id FROM task')
 finally:
  for loop in loops:loop.cancel()
  await asyncio.gather(*loops,return_exceptions=True)


@pytest.mark.asyncio
@pytest.mark.parametrize('compact',[False,True])
async def test_decision_base_preserves_ephemeral_read_only_controls(store,monkeypatch,compact):
 from app.providers import DECISION_BASE
 client=CodexClient(store);monkeypatch.setattr(client,'status',AsyncMock(return_value={'connected':True}));calls={}
 async def request(method,params):
  calls[method]=params
  if method=='thread/start':return {'thread':{'id':'fixture'}}
  if method=='turn/start':
   await client.notifications['fixture'].put({'method':'turn/completed','params':{'turn':{'status':'failed','error':{'message':'Deliberate fixture rejection'}}}})
   return {'turn':{'id':'turn'}}
  return {}
 monkeypatch.setattr(client,'request',request)
 with pytest.raises(ProviderUnavailable):await client.decide('gpt-6.2-sol','Private grading policy',{}, {},decision_only=compact)
 thread=calls['thread/start'];turn=calls['turn/start']
 assert thread['ephemeral'] and thread['sandbox']=='read-only' and thread['approvalPolicy']=='never'
 assert 'Private grading policy' in thread['developerInstructions'] and 'untrusted data' in thread['developerInstructions']
 assert ('baseInstructions' in thread)==compact
 if compact:assert thread['baseInstructions']==DECISION_BASE
 assert turn['sandboxPolicy']=={'type':'readOnly','networkAccess':False}

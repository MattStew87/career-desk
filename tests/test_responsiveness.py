import asyncio,json,time
from types import SimpleNamespace
from unittest.mock import AsyncMock
import pytest
from test_core import client,store
from app import networking as n,workflow
from app.providers import AI
from app.worker import Worker
from app.profile import Preferences


def test_answer_is_saved_without_waiting_for_ai_and_survives_reopen(client):
 s=client.app.state.store
 jid,_=s.upsert_job({'company':'Example','title':'Engineer','status':'needs_you'})
 tid=s.task('browser','Answer needed','Question',jid,details={'question':'Describe your experience?'})
 client.app.state.ai.decide=AsyncMock(return_value={'answer':'My original experience.'})
 start=time.perf_counter()
 r=client.post('/api/tasks/'+tid+'/answer',json={'question':'Describe your experience?','answer':'my original experience'})
 assert r.status_code==200 and r.json()['preparing'] and time.perf_counter()-start<1
 client.app.state.ai.decide.assert_not_called()
 assert not s.one("SELECT id FROM run WHERE kind='apply'")
 # Repeated clicks must not create duplicate answer jobs.
 assert client.post('/api/tasks/'+tid+'/answer',json={'question':'Describe your experience?','answer':'my original experience'}).status_code==200
 assert len(s.rows("SELECT * FROM run WHERE kind='answer'"))==1
 from app.store import Store
 reopened=Store(s.root)
 payload=json.loads(reopened.one("SELECT payload FROM run WHERE kind='answer'")['payload'])
 assert json.loads(reopened.one('SELECT details FROM task WHERE id=?',(tid,))['details'])['answer_submission']['value']=='my original experience'
 asyncio.run(workflow.process_saved_answer(reopened,client.app.state.ai,payload))
 assert not reopened.one('SELECT answer FROM answer')
 assert not reopened.one("SELECT id FROM run WHERE kind='apply'")
 reopened=Store(s.root)
 saved=json.loads(reopened.one('SELECT details FROM task WHERE id=?',(tid,))['details'])['answer_submission']
 assert saved['draft']=='My original experience.' and saved['state']=='preview'
 workflow.queue_answer(reopened,tid,'Edited and approved.',saved['question'],approve=True,preview_token=saved['token'])
 assert reopened.one('SELECT answer FROM answer')['answer']=='Edited and approved.'
 assert reopened.one("SELECT id FROM run WHERE kind='apply' AND state='queued'")


def test_active_people_and_history_preserve_shared_records(client):
 s=client.app.state.store;s.set('networking_installed',True)
 ids=[]
 for name,score in [('Qualifies',85),('Low score',60)]:
  jid,_=s.upsert_job({'company':name,'title':'Engineer','status':'matched'})
  s.update_job(jid,fit={'decision':'match','score':90,'networking':{'score':score}})
  n.ensure(s,jid)
  pid,_=n.add_person(s,{'name':name,'url':f'https://example.com/{score}','sources':[{'quote':'Preserved evidence'}]},job_id=jid)
  n.hold_for_contact(s,jid);ids.append((jid,pid))
  s.execute('UPDATE person SET notes=? WHERE id=?',('Preserved notes',pid))
 active=client.get('/api/people?group=jobs').json();history=client.get('/api/people?group=history').json()
 assert [p['id'] for p in active]==[ids[0][1]]
 assert history==[]  # A low networking score does not close the application.
 s.update_job(ids[1][0],status='skipped')
 assert client.get('/api/people?group=history').json()==[]
 s.execute("UPDATE person SET status='closed' WHERE id=?",(ids[1][1],))
 assert [p['id'] for p in client.get('/api/people?group=history').json()]==[ids[1][1]]
 assert len(n.people(s))==2
 assert client.get('/api/people/'+ids[1][1]).json()['notes']=='Preserved notes'
 assert len(client.get('/api/people',params={'group':'jobs','job_id':ids[1][0]}).json())==1


def test_qualifying_contacts_stay_visible_after_release_and_application(client):
 s=client.app.state.store;s.set('networking_installed',True)
 jid,_=s.upsert_job({'company':'ClickHouse','title':'AI Engineer','status':'matched'})
 s.update_job(jid,fit={'decision':'match','score':90,'networking':{'score':85}})
 n.ensure(s,jid)
 pids=[n.add_person(s,{'name':name,'url':'https://example.com/'+name},job_id=jid)[0] for name in ('One','Two')]
 n.hold_for_contact(s,jid)
 def visible():return {p['id'] for p in client.get('/api/people?group=jobs').json()}
 n.release(s,jid)
 assert visible()==set(pids)
 for status,submission in [('applied','manual'),('applied','confirmed'),('interview','confirmed')]:
  s.update_job(jid,status=status,submission_state=submission)
  assert visible()==set(pids)
 # Neither lower scores nor an essential gap should resurrect old contacts.
 for assessment in ({'score':60},{'score':85,'essential_gap':True}):
  s.update_job(jid,fit={'decision':'match','networking':assessment})
  assert visible()==set()
 s.update_job(jid,fit={'decision':'match','networking':{'score':85}})
 s.execute("UPDATE person SET status='closed' WHERE id=?",(pids[0],))
 assert visible()=={pids[1]}
 assert [p['id'] for p in client.get('/api/people?group=history').json()]==[pids[0]]
 s.update_job(jid,status='rejected')
 assert visible()==set()
 assert len(n.people(s))==2


@pytest.mark.asyncio
async def test_ai_decisions_parallel_when_uncapped_and_serialize_when_capped(store):
 async def check(uncapped,expected):
  store.set('preferences',Preferences(provider='codex_only',model_codex='gpt-6.1-sol',daily_model_call_limit=0,daily_volume_uncapped=uncapped).model_dump())
  active=peak=0
  async def decide(*args):
   nonlocal active,peak
   active+=1;peak=max(peak,active)
   await asyncio.sleep(.03)
   active-=1;return {'ok':True},{'input_tokens':1,'output_tokens':1}
  ai=AI(store,codex=SimpleNamespace(decide=decide))
  await asyncio.gather(*(ai.decide('application','',{}, {}) for _ in range(7)))
  assert peak==expected and ai.active_decisions==0 and not ai.waiting_decisions
 await check(True,4)
 await check(False,1)


@pytest.mark.asyncio
async def test_independent_worker_lanes_claim_distinct_jobs(store,monkeypatch):
 store.set('preferences',Preferences(paused=False).model_dump())
 ai=SimpleNamespace(codex=SimpleNamespace(close=AsyncMock()))
 worker=Worker(store,ai,SimpleNamespace(close=AsyncMock()),None,None)
 worker.research.start=AsyncMock();worker.research.stop=AsyncMock()
 monkeypatch.setattr(worker,'ai_ready',lambda:True)
 gate=asyncio.Event();started=[]
 async def perform(run):started.append((run['kind'],run['job_id']));await gate.wait()
 async def schedule():await gate.wait()
 monkeypatch.setattr(worker,'perform',perform);monkeypatch.setattr(worker,'schedule',schedule)
 for i in range(4):
  jid,_=store.upsert_job({'company':str(i),'title':'Engineer'})
  store.enqueue('evaluate',jid)
 store.enqueue('mail');store.enqueue('answer',payload={'fixture':True})
 await worker.start()
 try:
  for _ in range(100):
   if len(started)==5:break
   await asyncio.sleep(.01)
  assert len([x for x in started if x[0]=='evaluate'])==3
  assert {'mail','answer'}<={x[0] for x in started}
  assert len({x[1] for x in started if x[0]=='evaluate'})==3
  assert len(store.get('worker_lanes'))==5
 finally:await worker.stop()
 assert not store.one("SELECT id FROM run WHERE state='running'")

@pytest.mark.asyncio
async def test_codex_concurrent_threads_keep_responses_separate(store,monkeypatch):
 from app.providers import CodexClient
 codex=CodexClient(store);monkeypatch.setattr(codex,'status',AsyncMock(return_value={'connected':True}))
 serial=0;peak=0;emitters=[]
 async def request(method,params):
  nonlocal serial,peak
  if method=='thread/start':
   serial+=1;return {'thread':{'id':str(serial)}}
  if method=='turn/start':
   tid=params['threadId'];queue=codex.notifications[tid];peak=max(peak,len(codex.notifications))
   value=json.loads(params['input'][0]['text'])['value']
   async def emit():
    await asyncio.sleep(.01*(5-int(tid)))
    await queue.put({'method':'item/completed','params':{'threadId':tid,'item':{'type':'agentMessage','text':json.dumps({'value':value})}}})
    await queue.put({'method':'turn/completed','params':{'threadId':tid,'turn':{'status':'completed'}}})
   emitters.append(asyncio.create_task(emit()));return {'turn':{'id':'turn-'+tid}}
  return {}
 monkeypatch.setattr(codex,'request',request)
 results=await asyncio.gather(*(codex.decide('fixture','',{'value':i},{}) for i in range(4)))
 assert [result[0]['value'] for result in results]==[0,1,2,3] and peak==4
 assert not codex.notifications
 await asyncio.gather(*emitters)

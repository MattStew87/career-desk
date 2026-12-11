from unittest.mock import AsyncMock
import pytest
from test_core import client,store
from app import company_policy,workflow
from app.browser import BrowserRunner
from app.providers import AI,DailyLimitReached
from app.profile import Preferences
from app.worker import Worker


def test_temporary_volume_toggle_preserves_saved_limits(client):
 s=client.app.state.store
 s.set('preferences',Preferences(daily_limit=50,daily_match_limit=150,company_daily_limit=10).model_dump())
 assert client.put('/api/preferences',json={'daily_volume_uncapped':True}).status_code==200
 p=s.get('preferences');assert (p['daily_limit'],p['daily_match_limit'],p['company_daily_limit'])==(50,150,10)
 c=workflow.capacity(s);assert c['evaluation_limit']==c['submission_limit']==0
 p['paused']=False;s.set('preferences',p)
 assert 'limit' not in workflow.queue_feedback(s,'evaluate')['message']
 assert 'limit' not in workflow.queue_feedback(s,'apply')['message']
 worker=Worker(s,None,None,None,None);assert worker.daily_remaining() is None
 assert client.put('/api/preferences',json={'daily_volume_uncapped':False}).status_code==200
 assert worker.daily_remaining()==50 and workflow.capacity(s)['evaluation_limit']==150


@pytest.mark.asyncio
async def test_uncapped_grading_still_records_usage_and_restores_limit(store):
 p=Preferences(provider='api_only',model_api='fixture',daily_match_limit=1,daily_model_call_limit=0,daily_volume_uncapped=True).model_dump()
 store.set('preferences',p);store.secret('openai_key','fixture')
 ai=AI(store);ai.api=AsyncMock(return_value=({'ok':True},{'input_tokens':1,'output_tokens':1}))
 for _ in range(3):assert await ai.decide('match','',{}, {})=={'ok':True}
 assert workflow.capacity(store)['evaluations']==3
 p['daily_volume_uncapped']=False;store.set('preferences',p)
 with pytest.raises(DailyLimitReached):await ai.decide('match','',{}, {})


def test_uncapped_submission_keeps_duplicate_and_uncertain_guards(store,monkeypatch):
 p=Preferences(daily_limit=1,company_daily_limit=1,daily_volume_uncapped=True).model_dump();store.set('preferences',p)
 browser=BrowserRunner(store,None,None);monkeypatch.setattr(browser,'preflight',lambda *a,**kw:None)
 ids=[]
 for i in range(12):
  jid,_=store.upsert_job({'company':'Example','title':f'Engineer {i}','url':f'https://jobs.lever.co/example/role-{i}','status':'matched'})
  browser.reserve_submission(jid,f'https://jobs.lever.co/example/role-{i}')
  ids.append(jid)
 assert workflow.capacity(store)['submissions']==12
 with pytest.raises(ValueError,match='reconciled'):browser.reserve_submission(ids[0],'https://example.com')
 duplicate,_=store.upsert_job({'company':'Example','title':'Same role via another source','status':'matched','apply_url':'https://jobs.lever.co/example/role-0'})
 assert not company_policy.check(store,duplicate)['allowed']
 p['daily_volume_uncapped']=False;store.set('preferences',p)
 fresh,_=store.upsert_job({'company':'Example','title':'Fresh role','status':'matched'})
 assert not company_policy.check(store,fresh)['allowed']
 assert Worker(store,None,None,None,None).daily_remaining()<0

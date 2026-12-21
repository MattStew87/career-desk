import json
from unittest.mock import AsyncMock
import pytest
from test_core import store
from app.providers import AI, DailyLimitReached, ProviderUnavailable, complete_usage
from app.profile import Preferences
from app import workflow


@pytest.mark.asyncio
async def test_batch_counts_one_provider_call_and_four_evaluations(store):
 store.set('preferences',Preferences(provider='api_only',model_api='fixture',daily_match_limit=5,daily_model_call_limit=0).model_dump())
 store.secret('openai_key','fixture')
 ai=AI(store);ai.api=AsyncMock(return_value=({'results':[]},{'input_tokens':100,'output_tokens':20,'input_tokens_details':{'cached_tokens':70}}))
 await ai.decide('match','',{'jobs':[{}]*4},{'properties':{'results':{}}})
 assert workflow.capacity(store)['calls']==1
 assert workflow.capacity(store)['evaluations']==4
 with pytest.raises(DailyLimitReached):
  await ai.decide('match','',{'jobs':[{}]*2},{'properties':{'results':{}}})
 assert ai.api.await_count==1
 details=json.loads(store.one('SELECT details FROM usage_detail')['details'])
 assert details['evaluations']==4 and details['usage_complete'] is True
 row=store.one('SELECT input_tokens,output_tokens FROM usage')
 assert row['input_tokens']+row['output_tokens']==120


@pytest.mark.asyncio
async def test_failed_request_without_usage_is_visible_and_never_certified(store):
 store.set('preferences',Preferences(provider='api_only',model_api='fixture').model_dump())
 store.secret('openai_key','fixture')
 ai=AI(store);ai.api=AsyncMock(side_effect=ProviderUnavailable('fixture unavailable'))
 with pytest.raises(ProviderUnavailable):
  await ai.decide('match','',{}, {})
 row=store.one('SELECT outcome,details FROM usage_detail')
 assert row['outcome']=='failed'
 assert json.loads(row['details'])['usage_complete'] is False
 assert workflow.capacity(store)['calls']==1


@pytest.mark.parametrize('usage',[
 {},{'input_tokens':1},{'input_tokens':True,'output_tokens':1},
 {'input_tokens':10,'output_tokens':3,'input_tokens_details':{'cached_tokens':11}},
 {'input_tokens':10,'output_tokens':3,'output_tokens_details':{'reasoning_tokens':4}},
])
def test_incomplete_usage_cannot_pass_cost_gate(usage):
 assert not complete_usage(usage)


@pytest.mark.asyncio
async def test_pause_while_waiting_for_provider_prevents_new_batch_call(store):
 import asyncio
 from app.providers import ProviderCooldown
 store.set('preferences',Preferences(provider='api_only',model_api='fixture',paused=False).model_dump())
 store.set('batch_grading_enabled',True);store.secret('openai_key','fixture')
 started=asyncio.Event();release=asyncio.Event()
 async def api(*args):
  started.set();await release.wait()
  return {'ok':True},{'input_tokens':10,'output_tokens':2}
 ai=AI(store);ai.api=AsyncMock(side_effect=api)
 first=asyncio.create_task(ai.decide('application','',{},{}));await started.wait()
 second=asyncio.create_task(ai.decide('match','',{'jobs':[{}]},{'properties':{'results':{}}}))
 await asyncio.sleep(0)
 prefs=store.get('preferences');prefs['paused']=True;store.set('preferences',prefs)
 release.set();await first
 with pytest.raises(ProviderCooldown):await second
 assert ai.api.await_count==1


@pytest.mark.asyncio
async def test_cancelled_provider_request_is_recorded_as_unverified_spend(store):
 import asyncio
 store.set('preferences',Preferences(provider='api_only',model_api='fixture').model_dump())
 store.secret('openai_key','fixture')
 ai=AI(store);ai.api=AsyncMock(side_effect=asyncio.CancelledError())
 with pytest.raises(asyncio.CancelledError):await ai.decide('match','',{}, {})
 rows=store.rows('SELECT outcome,details FROM usage_detail')
 assert len(rows)==1
 assert rows[0]['outcome']=='cancelled'
 assert json.loads(rows[0]['details'])['usage_complete'] is False

from app.providers import codex_usage

@pytest.mark.parametrize('raw',[{'inputTokens':5},{'outputTokens':5}])
def test_codex_missing_usage_counter_cannot_be_certified(raw):
 assert not complete_usage(codex_usage(raw))


@pytest.mark.asyncio
@pytest.mark.parametrize('purpose,model,enabled,expected',[
 ('match','gpt-6.2-sol',True,True),('match','gpt-6.2-sol',False,False),
 ('application','gpt-6.2-sol',True,False),('match','different-model',True,False)])
async def test_compact_base_is_explicit_match_only_approved_model(store,purpose,model,enabled,expected):
 store.set('preferences',Preferences(provider='codex_only',model_codex=model).model_dump())
 store.set('grading_decision_only_enabled',enabled)
 codex=type('Codex',(),{})();codex.decide=AsyncMock(return_value=({'ok':True},{'input_tokens':10,'output_tokens':2}))
 ai=AI(store,codex=codex);await ai.decide(purpose,'policy',{}, {})
 assert bool(codex.decide.call_args.kwargs.get('decision_only'))==expected
 details=json.loads(store.one('SELECT details FROM usage_detail')['details'])
 assert details['decision_only']==expected

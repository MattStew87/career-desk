import copy
import json
from unittest.mock import AsyncMock
import pytest
from test_core import store
from test_generated_readers import BOARD,LISTING
from app import generated_readers as gr,reader_repairs as repairs


def source(store,enabled=True):
 store.set('preferences',{'paused':False})
 old=gr.propose(BOARD,LISTING)
 store.execute("INSERT INTO source(id,kind,name,locator,enabled,last_error) VALUES('reader','generated','Example',?,?,'Structure changed')",(json.dumps(old),int(enabled)))
 store.set(gr.attempt_key('Example',BOARD),{'state':'unavailable','attempts':1})
 candidate=copy.deepcopy(old)
 candidate['tests']={'checks':list(repairs.CHECKS),'sample_urls':['https://example.org/opportunities/one','https://example.org/opportunities/two']}
 return old,candidate


@pytest.mark.asyncio
async def test_repair_validates_promotes_enabled_source_and_retains_rollback(store,monkeypatch):
 old,candidate=source(store)
 monkeypatch.setattr(gr,'build',AsyncMock(return_value=candidate))
 monkeypatch.setattr(gr,'fetch_jobs',AsyncMock(return_value=[{'id':1},{'id':2}]))
 result=await repairs.repair(store,'reader')
 assert result['state']=='validated'
 row=store.one("SELECT * FROM source WHERE id='reader'")
 assert row['enabled']==1 and row['last_error'] is None
 assert json.loads(row['locator'])['tests']['parser_revision']==gr.PARSER_REVISION
 previous=json.loads((store.root/result['rollback']).read_text())
 assert json.loads(previous['source']['locator'])==old
 assert previous['attempt']=={'state':'unavailable','attempts':1}
 assert not store.rows('SELECT * FROM job') and not store.rows("SELECT * FROM run WHERE kind='apply'")


@pytest.mark.asyncio
async def test_failed_runtime_validation_never_promotes_locator(store,monkeypatch):
 old,candidate=source(store)
 monkeypatch.setattr(gr,'build',AsyncMock(return_value=candidate))
 monkeypatch.setattr(gr,'fetch_jobs',AsyncMock(side_effect=ValueError('No complete detail')))
 result=await repairs.repair(store,'reader')
 assert result['state']=='unavailable'
 assert json.loads(store.one("SELECT locator FROM source WHERE id='reader'")['locator'])==old
 assert store.get(gr.attempt_key('Example',BOARD))['state']=='unavailable'
 assert store.one("SELECT enabled FROM source WHERE id='reader'")['enabled']==1


@pytest.mark.asyncio
async def test_disabled_or_paused_sources_never_repair(store,monkeypatch):
 source(store,enabled=False)
 build=AsyncMock();monkeypatch.setattr(gr,'build',build)
 assert (await repairs.repair(store,'reader'))['state']=='ineligible'
 assert repairs.schedule(store)==0
 store.execute("UPDATE source SET enabled=1 WHERE id='reader'")
 store.set('preferences',{'paused':True})
 assert (await repairs.repair(store,'reader'))['state']=='paused'
 assert repairs.schedule(store)==0
 build.assert_not_called()


@pytest.mark.asyncio
async def test_changed_controls_abort_before_promotion(store,monkeypatch):
 old,candidate=source(store)
 async def changed(*args):
  store.set('preferences',{'paused':True});return candidate
 monkeypatch.setattr(gr,'build',changed)
 fetch=AsyncMock();monkeypatch.setattr(gr,'fetch_jobs',fetch)
 result=await repairs.repair(store,'reader')
 assert result['state']=='retry'
 assert json.loads(store.one("SELECT locator FROM source WHERE id='reader'")['locator'])==old
 fetch.assert_not_called()


@pytest.mark.asyncio
async def test_user_disable_during_postcheck_is_preserved_on_rollback(store,monkeypatch):
 old,candidate=source(store)
 monkeypatch.setattr(gr,'build',AsyncMock(return_value=candidate))
 async def disabled(*args):
  store.execute("UPDATE source SET enabled=0 WHERE id='reader'");return [{},{}]
 monkeypatch.setattr(gr,'fetch_jobs',disabled)
 result=await repairs.repair(store,'reader')
 assert result['state']=='retry'
 row=store.one("SELECT enabled,locator FROM source WHERE id='reader'")
 assert row['enabled']==0 and json.loads(row['locator'])==old


def test_schedule_deduplicates_and_respects_per_revision_retry_budget(store):
 source(store)
 assert repairs.schedule(store)==1
 assert repairs.schedule(store)==1
 assert len(store.rows("SELECT * FROM run WHERE kind='reader_repair'"))==1
 store.set(repairs.key('reader'),{'revision':gr.PARSER_REVISION,'state':'retry','attempts':3})
 assert repairs.schedule(store)==0


@pytest.mark.asyncio
async def test_second_repair_cannot_start_while_first_lease_is_live(store,monkeypatch):
 import asyncio
 source(store)
 started=asyncio.Event();release=asyncio.Event()
 async def build(*args):
  started.set();await release.wait();raise ValueError('Fixture has no detail')
 monkeypatch.setattr(gr,'build',build)
 first=asyncio.create_task(repairs.repair(store,'reader'));await started.wait()
 second=await repairs.repair(store,'reader')
 assert second['state']=='cooldown'
 release.set();await first


def test_expired_checking_lease_is_recoverable_within_retry_budget(store):
 from app.store import now
 source(store)
 store.set(repairs.key('reader'),{'revision':gr.PARSER_REVISION,'state':'checking','attempts':1,'lease_until':now()-1,'next_attempt':now()+86400})
 assert repairs.schedule(store)==1


@pytest.mark.asyncio
async def test_candidate_runtime_validation_happens_before_locator_is_visible(store,monkeypatch):
 old,candidate=source(store)
 monkeypatch.setattr(gr,'build',AsyncMock(return_value=candidate))
 async def check(*args):
  assert json.loads(store.one("SELECT locator FROM source WHERE id='reader'")['locator'])==old
  return [{},{}]
 monkeypatch.setattr(gr,'fetch_jobs',check)
 assert (await repairs.repair(store,'reader'))['state']=='validated'


@pytest.mark.asyncio
async def test_validated_repair_can_rollback_later_without_reenabling_source(store,monkeypatch):
 old,candidate=source(store)
 monkeypatch.setattr(gr,'build',AsyncMock(return_value=candidate))
 monkeypatch.setattr(gr,'fetch_jobs',AsyncMock(return_value=[{},{}]))
 assert (await repairs.repair(store,'reader'))['state']=='validated'
 store.execute("UPDATE source SET enabled=0 WHERE id='reader'")
 assert repairs.rollback(store,'reader')
 row=store.one("SELECT locator,enabled FROM source WHERE id='reader'")
 assert json.loads(row['locator'])==old and row['enabled']==0
 assert repairs.rollback(store,'reader') is False


@pytest.mark.asyncio
async def test_session_phase_change_prevents_reader_promotion(store,monkeypatch):
 from app.store import now
 old,candidate=source(store)
 store.set('daily_sessions',True)
 store.execute("INSERT INTO daily_batch(id,day,state,started,profile_version) VALUES('batch','2026-12-21','searching',?,1)",(now(),))
 async def changed(*args):
  store.execute("UPDATE daily_batch SET state='applying' WHERE id='batch'")
  return candidate
 monkeypatch.setattr(gr,'build',changed)
 fetch=AsyncMock();monkeypatch.setattr(gr,'fetch_jobs',fetch)
 assert (await repairs.repair(store,'reader'))['state']=='retry'
 assert json.loads(store.one("SELECT locator FROM source WHERE id='reader'")['locator'])==old
 fetch.assert_not_called()

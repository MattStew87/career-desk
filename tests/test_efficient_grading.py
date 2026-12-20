import threading
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app import knowledge, matching, networking, networking_score
from app.profile import Profile
from app.sessions.engine import tick
from test_core import store
from test_daily_sessions import approve, posting, setup, start
from test_workflow import fit_result


@pytest.mark.asyncio
@pytest.mark.parametrize('interest,released', [(50, False), (20, True)])
async def test_daily_fit_scores_networking_once_only_after_approval(store, monkeypatch, interest, released):
    setup(store)
    start(store)
    jid, _ = store.upsert_job(posting(1))
    ai = SimpleNamespace(decide=AsyncMock(side_effect=[
        fit_result(role_track='ai', core_duty_quote='Build AI agents'),
        dict(interest=interest, experience=35, company=15, essential_gap=False, reason='Evidence'),
    ]))
    await matching.evaluate(store, ai, jid)
    purpose, prompt, _, schema, _ = ai.decide.await_args.args
    assert purpose == 'match'
    assert 'networking' not in schema['properties'] and networking_score.PROMPT not in prompt
    assert 'networking' not in store.job(jid)['fit']
    store.set('networking_installed', True)
    tick(store)
    assert not store.one("SELECT 1 FROM run WHERE kind='network_score'")
    approve(store, [jid])
    monkeypatch.setattr('app.sessions.engine.readiness', lambda _: [])
    tick(store)
    tick(store)
    assert not networking.qualifies_for_hold(store, store.job(jid))
    assert not store.one("SELECT 1 FROM run WHERE kind='apply'")
    assert not store.one("SELECT 1 FROM research_run WHERE job_id=?", (jid,))
    run = store.claim(('network_score',))
    assert run and run['job_id'] == jid
    assert not store.claim(('network_score',))
    await networking_score.backfill(store, ai, jid)
    store.finish(run['id'])
    assert networking.ensure(store, jid) is released
    assert networking.qualifies_for_hold(store, store.job(jid)) is not released
    assert bool(store.one("SELECT 1 FROM research_run WHERE job_id=? AND state='queued'", (jid,))) is not released
    assert ai.decide.await_count == 2


def test_failed_networking_score_does_not_reset_worker_retry_limit(store):
    store.set('networking_installed', True)
    jid, _ = store.upsert_job(dict(posting(2), status='matched'))
    store.update_job(jid, fit=fit_result(networking_deferred=True))
    assert not networking.ensure(store, jid)
    run = store.claim(('network_score',))
    store.finish(run['id'], 'failed', 'Provider failed')
    task = store.task('worker', 'Scoring failed', 'Provider failed', jid, key='run:'+run['id'])
    assert not networking.ensure(store, jid)
    assert not store.claim(('network_score',))
    store.execute("UPDATE task SET state='done' WHERE id=?", (task,))
    assert not networking.ensure(store, jid)
    assert store.claim(('network_score',))


@pytest.mark.asyncio
async def test_grading_cache_keys_only_actual_evidence_rubric_and_model(store, monkeypatch):
    thread = threading.get_ident()
    facts = dict(evidence=[dict(source='resume:1', text='Production pipelines')], sources_searched=1)
    def search(*args, **kwargs):
        assert threading.get_ident() != thread
        return facts
    monkeypatch.setattr(knowledge, 'search', search)
    ai = SimpleNamespace(decide=AsyncMock(side_effect=lambda *args: fit_result()))
    job = dict(posting(1), salary_min=None, salary_max=None, currency='USD', salary_period='year')
    profile = Profile().model_dump()
    async def grade():
        return await matching.grade(store, ai, job, profile)
    await grade()
    profile.update(email='test@example.com', auto_submit=True)
    facts['sources_searched'] += 1
    store.set('preferences', {'model_routes': {'application': {'codex': 'different'}}})
    await grade()
    assert ai.decide.await_count == 1
    facts['evidence'][0]['text'] += ' with Kafka'
    await grade()
    store.set('preferences', {'model_routes': {'match': {'codex': 'different'}}})
    await grade()
    monkeypatch.setattr(matching, 'MATCH_PROMPT', matching.MATCH_PROMPT + ' Updated policy')
    await grade()
    monkeypatch.setitem(matching.FIT_SCHEMA['properties'], 'test_change', matching.STR)
    await grade()
    job['description'] += ' Must work weekends.'
    await grade()
    assert ai.decide.await_count == 6

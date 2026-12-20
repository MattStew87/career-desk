import asyncio
from datetime import datetime, timezone

import pytest

from app import sessions
from app.sessions.engine import tick, dashboard
from app.store import now
from test_core import store
from test_daily_sessions import setup, posting, start


def stage(store, index, **values):
    jid,added=store.upsert_job({**posting(index),**values})
    assert added
    store.enqueue('evaluate',jid)
    return jid


def test_global_order_backfill_and_unused_candidates(store):
    setup(store)
    sessions.action(store,'start',{'id':None})
    old=[stage(store,i,posted_at='2020-03-01') for i in range(45)]
    assert not store.claim(('evaluate',))
    fresh=stage(store,50,posted_at=datetime.now(timezone.utc).isoformat())
    tick(store)
    assert not store.claim(('evaluate',))
    store.finish(store.claim(('scan',))['id'])
    tick(store)
    assert len(store.rows("SELECT id FROM run WHERE kind='evaluate' AND state='queued'"))==40
    for i in range(40):
        run=store.claim(('evaluate',))
        if not i:assert run['job_id']==fresh
        store.update_job(run['job_id'],status='matched',fit={'score':59 if i<2 else 83})
        store.finish(run['id'])
    tick(store)
    for i in range(2):
        run=store.claim(('evaluate',))
        store.update_job(run['job_id'],status='review',fit={'score':60})
        store.finish(run['id'])
    assert not store.claim(('evaluate',))
    tick(store)
    assert dashboard(store)['shortlisted']==40
    assert not store.one("SELECT 1 FROM run WHERE state IN ('queued','staged')")
    assert not store.one("SELECT 1 FROM run WHERE kind='apply'")
    assert store.job(old[-1])['status']=='discovered'
    sessions.action(store,'finish',{'id':dashboard(store)['id'],'skip_all':True})
    start(store)
    assert stage(store,44)==old[-1]


def test_import_deadline_keeps_slow_backlog_and_waits_for_active_import(store):
    setup(store)
    for i in range(2):store.enqueue('import',payload={'url':f'https://example.org/{i}'})
    start(store)
    run=store.claim(('import',))
    store.execute("UPDATE daily_batch SET started=started-500")
    stage(store,2)
    assert not store.claim(('import',))
    tick(store)
    assert not store.claim(('evaluate',))
    store.finish(run['id'],'failed','Cannot read')
    tick(store)
    store.finish(store.claim(('evaluate',))['id'],'failed','No grade')
    tick(store)
    assert dashboard(store)['state']=='finished'
    assert dashboard(store)['failures']==2
    assert store.one("SELECT 1 FROM run WHERE state='queued' AND kind='import'")


def test_listing_counters_and_uncertain_publication_date(store):
    setup(store)
    start(store)
    batch=dashboard(store)
    store.event('scan','Board scan',details={'batch':batch['id'],'listings':11000,'partial':2})
    stage(store,1)
    assert dashboard(store)['listings']==11000
    assert dashboard(store)['partial']==2
    assert sessions.rank({'posted_at':None,'created_at':now()},now())[0]<2


@pytest.mark.asyncio
@pytest.mark.parametrize('expired',[False, True])
async def test_third_import_failure_stays_stopped(store,expired):
    from app.worker import Worker, ResearchUnavailable
    worker=Worker(store,None,None,None,None)
    setup(store)
    rid=store.enqueue('import',payload={'url':'https://www.linkedin.com/jobs/view/1023456789','previous_attempts':2})
    start(store)
    async def fail(run):
        if expired:raise ResearchUnavailable('Sign-in required')
        raise TimeoutError()
    worker.perform=fail
    loop=asyncio.create_task(worker.loop(('import',)))
    try:
        for _ in range(30):
            row=store.one('SELECT attempts,state FROM run WHERE id=?',(rid,))
            if row['attempts'] and row['state']!='running':break
            await asyncio.sleep(.01)
        assert row=={'state':'failed','attempts':1}
    finally:
        loop.cancel()
        await asyncio.gather(loop,return_exceptions=True)


def test_company_schedule_reads_one_snapshot(store,monkeypatch):
    from app import company_boards
    setup(store)
    start(store)
    for i in range(5):stage(store,i)
    store.set('company_board_checks',{f'example {i}':{'state':'not_found','hiring_links':[]} for i in range(5)})
    calls=[]
    original=store.connect
    def count(*args,**kwargs):
        calls.append(1)
        return original(*args,**kwargs)
    monkeypatch.setattr(store,'connect',count)
    company_boards.schedule(store)
    assert len(calls)==1

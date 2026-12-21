"""Search ownership, bounded early grading and exhausting the original alert snapshot."""
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from app import sessions
from app.sessions.engine import dashboard, tick
from app.store import now
from test_core import store
from test_daily_sessions import setup, start, candidate
from test_search_waves import stage


def test_continue_after_slow_source_and_do_not_claim_future_mail(store):
    setup(store)
    due = store.enqueue('import', payload={'url':'https://example.org/first'})
    future = store.enqueue('import', payload={'url':'https://example.org/later'}, delay=60)
    start(store)
    with patch('time.time',return_value=now()+600):
        tick(store)
        run = store.claim(('import',))
        assert run and run['id'] == due
        store.finish(run['id'])
        assert not store.claim(('import',))
        tick(store)
        assert dashboard(store)['state'] == 'finished'
        assert store.one("SELECT state FROM run WHERE id=?", (future,))['state'] == 'queued'


def test_two_ticks_release_only_vacancies_while_source_runs(store):
    setup(store)
    sessions.action(store,'start',{'id':None})
    board = store.claim(('scan',))
    for i in range(39):
        candidate(store,i)
    for i in range(39,45):
        stage(store,i)
    with ThreadPoolExecutor(max_workers=2) as workers:
        list(workers.map(tick,[store,store]))
    run = store.claim(('evaluate',))
    assert run and not store.claim(('evaluate',))
    tick(store)
    assert not store.claim(('evaluate',))
    store.update_job(run['job_id'], status='matched', fit={'score':88})
    store.finish(run['id'])
    tick(store)
    assert dashboard(store)['state']=='searching'
    store.finish(board['id'])
    tick(store)
    assert dashboard(store)['shortlisted']==40
    assert store.get('preferences')['paused']
    assert not store.one('SELECT 1 FROM batch_item WHERE approved')
    assert not store.one("SELECT 1 FROM run WHERE kind='apply'")


def test_stop_before_more_imports_after_target(store):
    setup(store)
    store.enqueue('import',payload={'url':'https://example.org/held'})
    start(store)
    for i in range(40):
        candidate(store,i)
    tick(store)
    assert dashboard(store)['state']=='review'
    assert not store.claim(('import',))
    assert dashboard(store)['deferred_alerts']==1


def test_target_already_met_stops_new_import_claims_during_scan(store):
    setup(store)
    store.enqueue("import", payload={"url": "https://example.test/queued"})
    sessions.action(store, "start", {"id": None})
    scan = store.claim(("scan",))
    assert scan
    for index in range(40):
        candidate(store, index)
    tick(store)
    assert dashboard(store)["state"] == "searching"
    assert store.claim(("import",)) is None


def test_last_active_import_does_not_block_grading_already_staged_jobs(store):
    setup(store)
    store.enqueue("import", payload={"url": "https://example.test/queued"})
    start(store)
    active = store.claim(("import",))
    assert active
    jid = stage(store, 1)
    tick(store)
    assert dashboard(store)["state"] == "searching"
    run = store.claim(("evaluate",))
    assert run and run["job_id"] == jid


def test_pause_blocks_concurrent_refill_and_preserves_ready_work(store):
    setup(store)
    due = store.enqueue("import", payload={"url": "https://example.test/queued"})
    start(store)
    jid = stage(store, 1)
    tick(store)
    sessions.action(store, "pause", {"id": dashboard(store)["id"]})
    with ThreadPoolExecutor(max_workers=2) as workers:
        list(workers.map(tick, [store, store]))
    assert store.get("preferences")["paused"]
    assert not store.claim(("evaluate", "import", "scan", "apply"))
    assert not store.enqueue("apply", jid)
    assert store.one("SELECT state FROM run WHERE id=?", (due,))["state"] == "queued"
    assert store.one("SELECT state FROM run WHERE job_id=? AND kind='evaluate'", (jid,))["state"] == "queued"

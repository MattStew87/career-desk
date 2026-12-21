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

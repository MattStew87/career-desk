from app import overnight
from app.store import Store
from test_core import store
import pytest


def eligible(s, name='Example'):
    jid,_=s.upsert_job({'company':name,'title':'Engineer','status':'matched'})
    s.update_job(jid,fit={'decision':'match','score':85})
    return jid


def test_fixed_queue_blocks_all_grading_and_new_applications_across_restart(store):
    old=eligible(store)
    overnight.activate(store)
    new=eligible(store,'New')
    for kind in ['evaluate','network_score','scan','import','questions']:
        store.enqueue(kind,old)
    store.enqueue('apply',old);store.enqueue('apply',new);store.enqueue('mail')
    reopened=Store(store.root)
    assert reopened.claim(('evaluate','network_score','scan','import','questions')) is None
    assert reopened.claim(('apply',))['job_id']==old
    assert reopened.claim(('apply',)) is None
    assert reopened.claim(('mail',))['kind']=='mail'


def test_drain_finishes_only_when_runnable_work_is_done(store):
    jid=eligible(store)
    store.set('preferences',{'paused':False})
    overnight.activate(store)
    assert not overnight.finish_if_idle(store)
    store.enqueue('apply',jid)
    run=store.claim(('apply',))
    store.update_job(jid,status='needs_you')
    assert not overnight.finish_if_idle(store)  # In-flight work is protected.
    store.finish(run['id'],'waiting')
    assert overnight.finish_if_idle(store)
    assert store.get('preferences')['paused']
    assert store.get(overnight.KEY)['completed_at']
    store.enqueue('apply',jid)
    assert store.claim(('apply',)) is None
    store.enqueue('mail')
    assert store.claim(('mail',))


def test_held_job_does_not_keep_overnight_batch_running(store):
    jid=eligible(store)
    store.execute("INSERT INTO networking_job(job_id,fingerprint,state,updated_at) VALUES(?,'fixture','held',0)",(jid,))
    overnight.activate(store)
    store.enqueue('apply',jid)
    assert overnight.finish_if_idle(store)
    assert store.job(jid)['status']=='matched'


def test_job_research_remains_paused_in_application_only_mode(store):
    from app.research import Research
    overnight.activate(store)
    research=Research(store,None,None)
    research.enqueue('jobs:test')
    research.schedule()
    assert research.next_run() is None
    assert len(store.rows('SELECT id FROM research_run'))==1

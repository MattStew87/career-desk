"""Explicit Review approvals form one batch. Only selected roles can run."""

import pytest

from app import sessions
from app.sessions.engine import dashboard, tick
from test_core import client, store
from test_daily_sessions import setup, start, candidate, approve


def flagged_roles(s):
    setup(s)
    start(s)
    ids=[candidate(s,i,decision='review') for i in range(3)]
    tick(s)
    approve(s,ids)
    tick(s)
    return ids


def test_selected_flags_share_one_batch(client,monkeypatch):
    s=client.app.state.store
    first,second,other=flagged_roles(s)
    last=dashboard(s)['id']
    rows=client.get('/api/jobs?group=review&view=summary').json()
    reviewed={r['id']:r['review_version'] for r in rows if r['id']!=other}
    assert all('review_blockers' not in r for r in rows)
    assert client.get('/api/jobs/'+first).json()['review_blockers']
    monkeypatch.setattr('app.api.readiness',lambda _:[])
    monkeypatch.setattr('app.sessions.engine.readiness',lambda _:[])
    body={'id':last,'jobs':[first,second],'reviewed':reviewed}
    assert client.post('/api/batches/approve_review',json=body).is_success
    assert not client.post('/api/batches/approve_review',json=body).is_success
    batch=dashboard(s)
    assert batch['selected']==3 and batch['blocked']==3
    assert {j['job_id'] for j in s.rows('SELECT job_id FROM batch_item WHERE batch_id=?',(batch['id'],))}=={first,second}
    assert s.job(other)['status']=='review'
    assert s.one("SELECT job_id FROM task WHERE state='open' AND kind='review'")['job_id']==other
    tick(s)
    assert {s.claim(('apply',))['job_id'] for _ in range(2)}=={first,second}
    assert not s.claim(('apply',))


@pytest.mark.parametrize('case',['duplicate','empty','oversize','stale','pending','blocked','unapproved','hold'])
def test_reject_entire_changed_selection(store,case):
    first,second,_=flagged_roles(store)
    last=dashboard(store)['id']
    body={'id':last,'jobs':[first,second]}
    if case=='duplicate':body['jobs']=[first,first]
    if case=='empty':body['jobs']=[]
    if case=='oversize':body['jobs']=[str(i) for i in range(41)]
    if case=='stale':body['reviewed']={first:store.job(first)['updated_at'],second:0}
    if case=='pending':store.update_job(second,submission_state='pending')
    if case=='blocked':store.task('browser','Question','',second,details={'question':'Why this role?'})
    if case=='unapproved':store.execute('UPDATE batch_item SET approved=0 WHERE job_id=?',(second,))
    if case=='hold':store.execute("INSERT INTO networking_job(job_id,state,fingerprint,updated_at) VALUES(?,'held','test',1)",(second,))
    with pytest.raises(ValueError):
        sessions.action(store,'approve_review',body)
    assert dashboard(store)['id']==last
    assert store.get('preferences')['paused']
    assert store.job(first)['status']=='review' and not store.claim(('apply',))
    assert store.one("SELECT 1 FROM task WHERE state='open' AND kind='review' AND job_id=?",(first,))


def test_approve_existing_batch_flags_while_other_work_runs(store,monkeypatch):
    setup(store)
    start(store)
    ready=candidate(store,0)
    flags=[candidate(store,i,decision='review') for i in range(1,4)]
    tick(store)
    approve(store,[ready,*flags])
    bid=dashboard(store)['id']
    monkeypatch.setattr('app.sessions.engine.readiness',lambda _:[])
    tick(store)
    running=store.claim(('apply',))
    assert running['job_id']==ready
    body={'id':bid,'jobs':flags[:2]}
    sessions.action(store,'pause',{'id':bid})
    with pytest.raises(ValueError):
        sessions.action(store,'approve_review',body)
    assert store.get('preferences')['paused']
    sessions.action(store,'resume',{'id':bid})
    sessions.action(store,'approve_review',body)
    with pytest.raises(ValueError):
        sessions.action(store,'approve_review',body)
    batch=dashboard(store)
    assert batch['id']==bid and batch['selected']==4
    assert store.job(flags[2])['status']=='review'
    tick(store)
    assert {store.claim(('apply',))['job_id'] for _ in range(2)}==set(flags[:2])
    assert not store.claim(('apply',))

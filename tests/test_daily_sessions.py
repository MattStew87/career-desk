from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app import matching, sessions, roles
from app.sessions.schema import activate
from app.sessions.engine import tick, dashboard
from app.store import now
from test_core import store, client
from test_workflow import fit_result


def setup(store):
    store.set('preferences',{'paused':True,'min_score':60,'daily_volume_uncapped':True})
    store.set('profile',{'apply_with_missing_terms':True,'auto_submit':True})
    activate(store)


def start(store):
    sessions.action(store,'start',{'id':dashboard(store)['id']})
    run=store.claim(('scan',))
    assert run
    store.finish(run['id'])


def posting(i):
    return dict(title='AI Engineer', company='Example '+str(i),url=f'https://example.org/jobs/{i}',
                status='discovered',location='Remote US',description='Build AI agents for internal teams.')


def candidate(store,i,score=80,decision='match'):
    jid,new=store.upsert_job(posting(i))
    if new:
        store.update_job(jid,fit=fit_result(score=score,role_track='ai',decision=decision),status='review' if decision=='review' else 'matched')
    return jid


def approve(store,ids):
    sessions.action(store,'approve',{'id':dashboard(store)['id'],'jobs':ids})


def test_retire_and_reenter_only_when_observed(store):
    old,_=store.upsert_job(posting(1))
    store.update_job(old,status='needs_you',answers={'test':'old'},fit={'manual_approved':True})
    store.task('browser','Q','',old,details={'question':'Example?'})
    protected=[]
    for index,status in enumerate(('applied','rejected','uncertain','needs_you','skipped','review'),2):
        j,_=store.upsert_job(posting(index))
        store.update_job(j,status=status,fit={'score':87})
        if status=='review':store.event('submitting','Reserved',j)
        protected.append(j)
    setup(store)
    assert activate(store)=={}
    assert store.job(old)['archived'] and store.job(old)['answers']=={'test':'old'}
    assert all(not store.job(j)['archived'] for j in protected)
    start(store)
    assert dashboard(store)['searched']==0
    new,added=store.upsert_job(posting(1))
    assert new!=old and added
    assert not store.job(new)['answers'] and not store.job(new)['fit']
    assert store.job(new)['created_at']==store.job(old)['created_at']
    for index in range(1,8):
        assert not store.upsert_job(posting(index))[1]
    assert dashboard(store)['searched']==1


def test_batch_attempts_distinguish_retries_blocked_clicks_and_older_runs(store):
    setup(store)
    start(store)
    failed,prevented,resumed=[candidate(store,i) for i in range(3)]
    tick(store)
    approve(store,[failed,prevented,resumed])
    previous=dashboard(store)['started']-1
    store.event('submitting','Earlier batch',resumed)
    store.execute("UPDATE event SET created_at=? WHERE job_id=? AND kind='submitting'",(previous,resumed))
    for _ in range(2):
        store.event('submitting','Submission started',failed)
        store.event('submission_rejected','Employer form declined the request',failed)
    store.event('submission_prevented','No request sent',prevented)
    store.event('submission_click','Clicked a form button',prevented)
    store.event('submission_blocked','Stopped by the form',prevented)
    summary=dashboard(store)
    assert (summary['selected'],summary['attempted'],summary['confirmed'])==(3,1,0)
    rows={row['id']:row for row in summary['items']}
    assert rows[failed]['attempted'] and rows[failed]['last_submission']=='submission_rejected'
    assert not rows[prevented]['attempted'] and rows[prevented]['last_submission']=='submission_prevented'
    assert not rows[resumed]['attempted'] and rows[resumed]['last_submission'] is None


def test_shortlist_parallel_approval_and_next(store,monkeypatch):
    setup(store)
    start(store)
    ids=[candidate(store,i,61+i%38) for i in range(46)]
    outsider=ids[0]
    assert not store.enqueue('apply',outsider)
    tick(store)
    b=dashboard(store)
    assert b['state']=='review' and len(b['items'])==40 and b['items'][0]['score']==98
    picks=[j['id'] for j in b['items'][:3]]
    with pytest.raises(ValueError):approve(store,[picks[0],outsider])
    assert store.job(picks[0])['archived']
    approve(store,picks)
    with pytest.raises(ValueError):approve(store,picks)
    monkeypatch.setattr('app.sessions.engine.readiness',lambda _:[])
    tick(store)
    sessions.action(store,'pause',{'id':b['id']})
    assert not store.claim(('apply',))
    with store.connect() as c, pytest.raises(ValueError):sessions.authorize(c,picks[0])
    sessions.action(store,'resume',{'id':b['id']})
    with ThreadPoolExecutor(2) as pool:
        runs=list(pool.map(lambda _:store.claim(('apply',)),range(2)))
    assert len({r['job_id'] for r in runs})==2
    for r in runs+[store.claim(('apply',))]:
        assert r['job_id'] in picks
        store.update_job(r['job_id'],status='needs_you')
        store.finish(r['id'])
    tick(store)
    b=dashboard(store)
    assert b['state']=='finished' and not b['can_start']
    assert (b['searched'],b['shortlisted'],b['selected'],b['blocked'])==(46,40,3,3)
    assert [r['id'] for r in b['items'] if r['blocks_next']]==picks
    assert len(store.rows("SELECT id FROM job WHERE status='skipped' AND archived=0"))==37
    assert store.job(outsider)['archived']
    with pytest.raises(ValueError,match='Resolve or skip'):start(store)
    for jid in picks:store.update_job(jid,status='skipped')
    assert dashboard(store)['can_start']
    start(store)
    for i in range(46):candidate(store,i)
    tick(store)
    b2=dashboard(store)
    assert len(b2['items'])==6
    assert not set(j['id'] for j in b2['items']) & set(j['id'] for j in b['items'])


@pytest.mark.asyncio
async def test_grading_and_review_gate(store):
    setup(store)
    start(store)
    for i,track,quote in [(1,'ai','Build AI agents'),(2,'outside','Build AI agents'),(3,'ai','invented')]:
        jid,_=store.upsert_job(posting(i))
        ai=SimpleNamespace(decide=AsyncMock(return_value=fit_result(role_track=track,core_duty_quote=quote,decision='review')))
        await matching.evaluate(store,ai,jid)
        assert store.job(jid)['status']==('review' if i==1 else 'skipped')
    tick(store)
    assert not store.rows("SELECT * FROM task WHERE state='open'")
    approve(store,[dashboard(store)['items'][0]['id']])
    assert store.one("SELECT 1 FROM task WHERE kind='review' AND state='open'")
    assert not store.claim(('apply',))


def test_protected_report(client):
    s=client.app.state.store
    jid,_=s.upsert_job(dict(posting(2),status='needs_you'))
    setup(s)
    assert client.get('/api/state?scope=today').json()['batch']['state']=='idle'
    assert client.post('/api/worker/start').status_code>=400
    endpoint=f'/api/jobs/{jid}/reported'
    assert client.post(endpoint,json={'outcome':'received'}).status_code>=400
    assert client.post(endpoint,json={'outcome':'pending'}).is_success
    assert s.job(jid)['submission_state']=='pending'
    assert not s.enqueue('apply',jid)
    assert client.post(endpoint,json={'outcome':'pending'}).status_code>=400
    assert client.post(f'/api/jobs/{jid}/reconcile',json={'outcome':'received','evidence':'Portal confirmed receipt'}).is_success


def test_freshness():
    row={'posted_at':'invalid','created_at':now()-21*86400}
    assert sessions.rank(row,now())[:2]==(0,'First seen')
    row['posted_at']='2026-01-01'
    assert sessions.rank(row,1767225600+7*86400)[:2]==(2.5,'Posted')


@pytest.mark.parametrize('title,text,yes',[
    ('Software Engineer','Build data pipelines.',True),
    ('Software Engineer','Prepare recurring reports and maintain dashboards.',False),
    ('Support Engineer','Automate ticket resolution.',True),
    ('Support Engineer','Answer tickets and reset passwords.',False),
    ('Software Engineer','Use a coding assistant to build mobile games.',False),
    ('Machine Learning Engineer','Build AI agents.',False),
    ('Database Reliability Engineer','Administer Postgres clusters.',False),
    ('Analytics Engineer','Manage dbt transformations.',True),
])
def test_track_gate(title,text,yes):
    assert roles.plausible(dict(title=title,description=text))==yes


def test_restart_safe_reservation_and_explicit_resume(client,monkeypatch):
    s=client.app.state.store
    browser=client.app.state.browser
    setup(s)
    start(s)
    first=candidate(s,1)
    second=candidate(s,2)
    tick(s)
    approve(s,[first])
    monkeypatch.setattr(browser,'preflight',lambda *args,**kw:None)
    with pytest.raises(ValueError):browser.reserve_submission(second,'https://example.org',human=True)
    client.app.state.worker.recover()
    assert s.get('preferences')['paused']
    with pytest.raises(ValueError):browser.reserve_submission(first,'https://example.org',human=True)
    sessions.action(s,'resume',{'id':dashboard(s)['id']})
    browser.reserve_submission(first,'https://example.org')
    with pytest.raises(ValueError):browser.reserve_submission(first,'https://example.org')
    assert len(s.rows("SELECT 1 FROM event WHERE kind='submitting'"))==1
    client.app.state.worker.recover()
    assert s.job(first)['status']=='uncertain'
    assert not s.claim(('apply',))


def test_limit_carryover_and_previous_review(store):
    setup(store)
    start(store)
    jid=candidate(store,1,decision='review')
    tick(store)
    approve(store,[jid])
    tick(store)
    prev=dashboard(store)
    assert prev['state']=='finished' and prev['blocked']==1
    sessions.action(store,'approve_review',{'id':prev['id'],'job_id':jid})
    assert store.job(jid)['fit']['manual_approved']
    store.set('preferences',{'paused':False,'daily_limit':1})
    store.event('submitting','Earlier attempt',candidate_id(store))
    tick(store)
    assert store.get('preferences')['paused']
    assert dashboard(store)['reason']=='Daily limit reached'
    assert not store.claim(('apply',))


def candidate_id(store):
    return store.upsert_job(dict(posting('unrelated'),status='applied'))[0]


def test_mail_stays_available_while_imports_and_legacy_tasks_wait(store):
    setup(store)
    jid=candidate_id(store)
    for kind in ('import','posting_check','network_score','evaluate','scan','mail'):
        store.enqueue(kind,jid if kind!='mail' else None)
    assert store.claim()['kind']=='mail'
    assert not store.claim()


def test_repeat_click_and_stale_approval_rejected(store):
    setup(store)
    start(store)
    a=candidate(store,1)
    tick(store)
    old=dashboard(store)['id']
    with pytest.raises(ValueError,match='review changed'):
        sessions.action(store,'finish',{'id':old})
    sessions.action(store,'finish',{'id':old,'skip_all':True})
    assert store.job(a)['status']=='skipped' and not store.job(a)['archived']
    assert dashboard(store)['can_start']
    with pytest.raises(ValueError):approve(store,[a])
    start(store)
    with pytest.raises(ValueError):sessions.action(store,'finish',{'id':old})
    assert dashboard(store)['state']=='searching'


def test_saic_cannot_take_a_shortlist_place(store):
    setup(store)
    start(store)
    jid=candidate(store,1,score=75)
    store.update_job(jid,company='SAIC')
    tick(store)
    assert not dashboard(store)['items']
    assert not store.claim(('apply',))
    assert not store.one('SELECT 1 FROM research_run WHERE job_id=?',(jid,))


@pytest.mark.parametrize("referral",[False,True])
def test_finished_batch_requires_explicit_hold_release_before_resume(client,monkeypatch,referral):
    from app import networking
    s=client.app.state.store
    setup(s)
    start(s)
    jid=candidate(s,1)
    tick(s)
    approve(s,[jid])
    body={'id':dashboard(s)['id'],'job_id':jid}
    sessions.action(s,'finish',body)
    if referral:
        s.update_job(jid,company='Sample Employer')
        s.set('employer_referrals',{'sample employer':'Sample referral'})
        s.set('employer_referral_min_scores',{'sample employer':75})
        networking.ensure(s,jid)
    else:
        s.set('networking_installed',True)
        networking.hold_for_contact(s,jid)
    monkeypatch.setattr('app.api.readiness',lambda _:[])
    url=f'/api/jobs/{jid}'
    detail=client.get(url).json()
    assert detail['networking']['research']['state']=='held'
    assert detail['previously_approved'] and not detail['can_continue']
    assert dashboard(s)['can_start']
    for _ in range(2):
        response=client.post('/api/batches/continue',json=body)
        assert not response.is_success and 'hold' in response.text
    assert client.post(url+'/networking/release',json={'expected_state':'held'}).is_success
    assert client.get(url).json()['can_continue']
    assert not dashboard(s)['can_start']
    assert 'Resolve or skip' in client.post('/api/batches/start',json=body).text
    assert s.rows('SELECT id,state FROM daily_batch')==[{'id':body['id'],'state':'finished'}]
    assert s.get('preferences')['paused'] and not s.claim(('apply',))
    assert client.post('/api/batches/continue',json=body).is_success
    assert dashboard(s)['state']=='applying' and not s.get('preferences')['paused']


def test_manual_form_answers_are_scoped_and_never_resume(client,monkeypatch):
    s=client.app.state.store
    setup(s)
    jid,_=s.upsert_job(dict(posting(3),status='needs_you'))
    url=f'/api/jobs/{jid}/'
    ask={'question':'What did you build?'}
    model=AsyncMock(return_value={'answerable':True,'answer':'A dashboard','sources':['resume:1']})
    monkeypatch.setattr(client.app.state.ai,'decide',model)
    monkeypatch.setattr('app.knowledge.search',lambda *a,**kw:{'evidence':[{'source':'resume:1','text':'Built a dashboard.'}]})
    assert client.post(url+'draft-answer',json=ask).json()['answer']=='A dashboard'
    assert not s.job(jid)['answers']
    assert client.post(url+'record-answer',json=dict(ask,answer='A private dashboard')).is_success
    assert client.post(url+'draft-answer',json=ask).json()['answer']=='A private dashboard'
    assert not client.post(url+'record-answer',json=dict(ask,answer='Stale')).is_success
    assert not client.post(url+'draft-answer',json={'question':'Do you consent?'}).json()['answer']
    assert model.await_count==1
    model.return_value['sources']=['unknown']
    assert not client.post(url+'draft-answer',json={'question':'Other project?'}).json()['answer']
    assert not client.post(url+'record-answer',json={'question':'Password','answer':'example'}).is_success
    assert client.post(url+'reported',json={'outcome':'pending'}).is_success
    assert client.post(url+'record-answer',json=dict(ask,previous='A private dashboard',answer='Dashboard')).is_success
    detail=client.get(url[:-1]).json()
    assert detail['reported_manually'] and detail['answers'][ask['question']]['value']=='Dashboard'
    assert detail['workflow_group']=='unconfirmed'
    assert not s.rows('SELECT * FROM answer') and not s.rows("SELECT * FROM run WHERE kind='apply'")
    assert s.get('preferences')['paused']
    other,_=s.upsert_job(dict(posting(4),status='uncertain',submission_state='pending'))
    assert not client.post(f'/api/jobs/{other}/record-answer',json=dict(ask,answer='Unrelated')).is_success


def test_new_evidence_does_not_regrade_frozen_reviews(store):
    from app import knowledge
    jid,_=store.upsert_job(posting(99))
    setup(store)
    store.update_job(jid,status='review',fit={'score':81,'concerns':['Google Cloud Platform experience']})
    knowledge.refresh_reviews(store,'Google Cloud Platform experience')
    assert not store.one("SELECT 1 FROM run WHERE kind='evaluate' AND job_id=?",(jid,))
    assert store.job(jid)['fit']['score']==81


@pytest.mark.asyncio
async def test_hunter_finishes_for_approved_contact_without_releasing_hold(client,monkeypatch):
    from app import hunter, networking, openenrich
    monkeypatch.setattr(openenrich,"find",AsyncMock(return_value=None))
    s=client.app.state.store
    setup(s)
    s.set('networking_installed',True)
    s.secret('hunter_key','temporary-test-value')
    monkeypatch.setattr('app.sessions.engine.readiness',lambda _:[])
    find=AsyncMock(return_value=None)
    monkeypatch.setattr(hunter,'find',find)
    start(s)
    jid=candidate(s,1,score=90)
    s.update_job(jid,fit={**s.job(jid)['fit'],'networking':{'score':90,'essential_gap':False}})
    tick(s)
    approve(s,[jid])
    networking.ensure(s,jid)
    run=s.one("SELECT * FROM research_run WHERE job_id=?",(jid,))
    networking.complete(s,run,[{'name':'Ada Example','company':'Example 1','url':'https://example.org/team/ada','email_contact':None}])
    s.execute("UPDATE research_run SET state='done' WHERE job_id=?",(jid,))
    tick(s)
    assert dashboard(s)['state']=='applying'
    check=s.claim(('contact_email',))
    assert check and check['job_id']==jid
    await client.app.state.worker.perform(check)
    s.finish(check['id'])
    tick(s)
    find.assert_awaited_once()
    assert dashboard(s)['state']=='finished'
    assert dashboard(s)['items'][0]['stage']=='networking_hold'
    assert not s.one("SELECT 1 FROM run WHERE kind='apply'")


def waiting_questions(store,monkeypatch,count=1):
    monkeypatch.setattr('app.sessions.engine.readiness',lambda _:[])
    setup(store)
    start(store)
    jobs=[candidate(store,i) for i in range(count)]
    tick(store)
    approve(store,jobs)
    for jid in jobs:
        store.update_job(jid,status='needs_you')
        store.task('browser','Answer needed','',jid,details={'question':'Have you used Python?'})
    tick(store)
    assert dashboard(store)['state']=='finished'
    return jobs


def answer_question(store,jid,**kwargs):
    from app.workflow import queue_answer
    tid=store.one("SELECT id FROM task WHERE job_id=? AND dedup_key='browser:'||job_id AND state='open'",(jid,))['id']
    return queue_answer(store,tid,'Yes','Have you used Python?',**kwargs)


def test_answers_continue_only_explicitly_answered_jobs(store,monkeypatch):
    first,second,third,other=waiting_questions(store,monkeypatch,4)
    store.update_job(second,company=store.job(first)['company'])
    store.update_job(other,status='matched')
    related=store.one("SELECT id FROM task WHERE job_id=?",(second,))['id']
    answer_question(store,first,related=[related])
    batch=dashboard(store)
    assert batch['state']=='applying' and {r['id'] for r in batch['items']}=={first,second,third,other}
    assert {r['id'] for r in store.rows(f'SELECT id FROM job WHERE id IN ({sessions.MEMBERS})')}=={first,second}
    assert all(store.get('question_resolution:'+jid)['answer']=='Yes' for jid in (first,second))
    answer_question(store,third)
    assert dashboard(store)['id']==batch['id']
    tick(store)
    tick(store)
    assert sorted(r['job_id'] for r in store.rows("SELECT job_id FROM run WHERE kind='apply'"))==sorted([first,second,third])
    assert store.claim(('apply',))['job_id'] in (first,second,third)


@pytest.mark.parametrize('phase',['paused','searching','review','empty'])
def test_answer_waits_for_active_phase(store,monkeypatch,phase):
    jid,=waiting_questions(store,monkeypatch)
    # A continuation from a previous search has no slot in the current shortlist.
    store.execute("UPDATE batch_item SET position=NULL WHERE job_id=?",(jid,))
    start(store)
    if phase!='empty':
        pick=candidate(store,7)
    if phase in ('review','paused'):
        tick(store)
    if phase=='paused':
        approve(store,[pick])
        sessions.action(store,'pause',{'id':dashboard(store)['id']})
    before=dashboard(store)
    answer_question(store,jid)
    assert dashboard(store)['state']==before['state'] and dashboard(store)['id']==before['id']
    assert not store.claim(('apply',))
    if phase=='paused':
        assert store.get('preferences')['paused']
        sessions.action(store,'resume',{'id':before['id']})
    elif phase!='empty':
        tick(store)
        assert [j['id'] for j in dashboard(store)['items']]==[pick]
        assert dashboard(store)['searched']==1
        approve(store,[pick])
    else:
        tick(store)
    tick(store)
    assert store.one("SELECT 1 FROM run WHERE kind='apply' AND job_id=?",(jid,))


@pytest.mark.parametrize('gate',['unapproved','hold','agent','preview','drain','closed','saic'])
def test_answer_does_not_bypass_other_gates(store,monkeypatch,gate):
    jid,=waiting_questions(store,monkeypatch)
    if gate=='saic':store.update_job(jid,company='SAIC')
    if gate=='unapproved':store.execute('UPDATE batch_item SET approved=0')
    if gate=='hold':
        store.execute("INSERT INTO networking_job(job_id,state,fingerprint,updated_at) VALUES(?,'held','sample',1)",(jid,))
    if gate in ('agent','preview'):
        store.task('browser','Wait','',jid,key='sibling',details={} if gate=='agent' else
                   {'question':'Another question?','answer_submission':{'state':'preview'}})
    if gate=='drain':store.set('application_drain',{'enabled':True,'completed_at':1})
    if gate=='closed':store.execute("INSERT INTO posting_check(job_id,state) VALUES(?,'closed')",(jid,))
    answer_question(store,jid)
    tick(store)
    assert dashboard(store)['state']=='finished' and store.get('preferences')['paused']
    assert not store.claim(('apply',))
    if gate in ('agent','preview'):
        assert store.one("SELECT 1 FROM task WHERE dedup_key='sibling' AND state='open'")


def test_whole_request_survives_midnight_retries_and_finish(client):
    s=client.app.state.store
    setup(s)
    start(s)
    hold,pending,sent,rejected,skip,issue,question,research,ready,flag=[candidate(s,i) for i in range(10)]
    tick(s)
    origin=dashboard(s)
    approve(s,[row['id'] for row in origin['items']])
    s.execute("UPDATE daily_batch SET day='2020-01-01',started=started-86400")
    started=dashboard(s)['started']
    for jid,state in [(hold,'held'),(research,'blocked')]:
        s.execute("INSERT INTO networking_job(job_id,state,fingerprint,updated_at) VALUES(?,?,'test',1)",(jid,state))
    s.update_job(pending,status='uncertain',submission_state='pending')
    s.update_job(sent,status='applied',submission_state='confirmed')
    s.event('submitting','Submission started',sent)
    s.update_job(rejected,status='rejected')
    s.update_job(skip,status='skipped')
    s.update_job(issue,status='needs_you')
    s.update_job(question,status='needs_you')
    s.task('browser','Question','',question,details={'question':'Which country?'})
    s.update_job(flag,status='review')
    sessions.action(s,'pause',{'id':origin['id']})
    with pytest.raises(ValueError):sessions.action(s,'finish',{'id':origin['id'],'skip_all':True})
    sessions.action(s,'finish',{'id':origin['id']})
    for _ in range(2):
        sessions.action(s,'continue',{'id':dashboard(s)['id'],'job_id':ready})
        active=dashboard(s)
        assert active['id']!=origin['id'] and active['started']==started and not active['today']
        assert active['shortlisted']==active['selected']==active['graded']==active['searched']==10
        assert (active['attempted'],active['confirmed'])==(1,1)
        assert [r['id'] for r in active['items']]==[r['id'] for r in origin['items']]
        assert [r['id'] for r in active['items'] if r['research_blocked']]==[research]
        assert {r['stage'] for r in active['items'] if r['blocks_next']}=={
            'agent_issue','needs_input','finding_contacts','ready','review'}
        sessions.action(s,'finish',{'id':active['id']})
        batch=client.get('/api/state?scope=today').json()['batch']
        assert not batch['can_start'] and batch['blocked']==5
        assert 'Resolve or skip' in client.post('/api/batches/start',json={'id':batch['id']}).text
    s.execute("INSERT INTO research_run(id,run_key,job_id,state,available_at,created_at,updated_at) VALUES('retry','retry',?,'queued',1,1,1)",(research,))
    for jid in (issue,question,research,ready,flag):
        assert client.post(f'/api/jobs/{jid}/skip').is_success
    assert s.one("SELECT state FROM research_run WHERE id='retry'")['state']=='cancelled'
    assert dashboard(s)['can_start']
    assert 'batch changed' in client.post('/api/batches/start',json={'id':origin['id']}).text
    start(s)
    tick(s)
    empty=dashboard(s)
    assert empty['can_start'] and not empty['items'] and empty['searched']==empty['blocked']==0


def test_legacy_deselection_preserves_history_and_protected_receipts(store):
    setup(store)
    start(store)
    legacy,protected,unchecked=[candidate(store,i) for i in range(3)]
    tick(store)
    store.update_job(protected,status='applied',submission_state='confirmed',applied_at=now())
    sessions.action(store,'finish',{'id':dashboard(store)['id'],'skip_all':True})
    assert store.job(protected)['status']=='applied'
    assert store.job(unchecked)['status']=='skipped'
    store.update_job(legacy,archived=1,status='matched')
    batch=dashboard(store)
    assert batch['can_start']
    assert {row['id']:row['stage'] for row in batch['items']}=={protected:'applied',legacy:'skipped',unchecked:'skipped'}
    assert store.job(legacy)['archived'] and store.job(legacy)['status']=='matched'


def test_only_one_new_search_after_resolution(store):
    setup(store)
    start(store)
    tick(store)
    prev=dashboard(store)
    def launch(_):
        try:
            return sessions.action(store,'start',{'id':prev['id']})['ok']
        except ValueError as e:
            assert 'batch changed' in str(e)
            return False
    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(launch,range(2)))==[False,True]
    assert not dashboard(store)['can_start']
    assert len(store.rows("SELECT 1 FROM run WHERE kind='scan' AND state='queued'"))==1


def research_pick(client, *, paused=False, pending=False):
    from app import networking
    s=client.app.state.store
    setup(s)
    s.set('networking_installed',True)
    start(s)
    jid,other=candidate(s,1),candidate(s,2)
    tick(s)
    approve(s,[jid,other])
    s.set('research_browser_mode','research')
    s.update_job(jid,fit=fit_result(networking={'score':90}))
    assert not networking.ensure(s,jid)
    if not pending:
        s.execute("UPDATE networking_job SET state='blocked' WHERE job_id=?",(jid,))
        s.execute("UPDATE research_run SET state='failed' WHERE job_id=?",(jid,))
    sessions.action(s,'pause' if paused else 'finish',{'id':dashboard(s)['id']})
    return s,jid


@pytest.mark.parametrize('action,pending',[('release',False),('retry',False),('retry',True)])
def test_contact_action_continues_only_requested_pick(client,monkeypatch,action,pending):
    from app import networking
    s,jid=research_pick(client,pending=pending)
    monkeypatch.setattr('app.sessions.engine.readiness',lambda _:[])
    url=f'/api/jobs/{jid}/networking/{action}'
    assert not client.get(f'/api/jobs/{jid}').json()['can_continue']
    with pytest.raises(ValueError,match='Retry contact research'):
        sessions.action(s,'continue',{'id':dashboard(s)['id'],'job_id':jid})
    body={'expected_state':'pending' if pending else 'blocked'}
    assert client.post(url,json=body).is_success
    assert dashboard(s)['state']=='applying' and not s.get('preferences')['paused']
    assert s.rows(f'SELECT id FROM job WHERE id IN ({sessions.MEMBERS})')==[{'id':jid}]
    duplicate=client.post(url,json=body)
    assert not duplicate.is_success or pending
    assert len(s.rows("SELECT id FROM daily_batch"))==2
    tick(s)
    if action=='retry':
        assert not s.claim(('apply',))
        assert len(s.rows("SELECT id FROM research_run WHERE state='queued'"))==1
        run=client.app.state.worker.research.next_run()
        assert run['job_id']==jid
        networking.complete(s,run,[])
    assert s.claim(('apply',))['job_id']==jid
    assert not s.claim(('apply',))


@pytest.mark.parametrize('action',['retry','release'])
def test_contact_action_keeps_explicit_pause(client,action):
    s,jid=research_pick(client,paused=True)
    assert client.post(f'/api/jobs/{jid}/networking/{action}',json={'expected_state':'blocked'}).is_success
    assert s.get('preferences')['paused'] and not s.claim(('apply',))
    assert client.app.state.worker.research.next_run() is None


def test_contact_decision_rejects_stale_stage_and_never_bypasses_hold(client):
    s,jid=research_pick(client)
    url=f'/api/jobs/{jid}'
    assert not client.post('/api/batches/continue',json={'id':dashboard(s)['id'],'job_id':jid}).is_success
    s.execute("UPDATE networking_job SET state='held' WHERE job_id=?",(jid,))
    for action in ('release','retry'):
        assert not client.post(url+'/networking/'+action,json={'expected_state':'blocked'}).is_success
        assert not client.post(url+'/networking/'+action).is_success
    assert not client.post(url+'/networking/retry',json={'expected_state':'held'}).is_success
    assert not s.one("SELECT 1 FROM research_run WHERE state='queued'")
    assert s.one('SELECT state FROM networking_job WHERE job_id=?',(jid,))['state']=='held'
    assert dashboard(s)['state']=='finished' and not s.claim(('apply',))


def test_stale_contact_decision_cannot_resume_an_active_pick_with_new_question(client):
    s,jid=research_pick(client,paused=True)
    s.task('browser','Question','',jid,details={'question':'Which city?'})
    for action in ('release','retry'):
        assert not client.post(f'/api/jobs/{jid}/networking/{action}',json={'expected_state':'blocked'}).is_success
    assert s.one('SELECT state FROM networking_job WHERE job_id=?',(jid,))['state']=='blocked'
    assert not s.one("SELECT 1 FROM run WHERE kind='apply' AND state='queued'")


@pytest.mark.parametrize('guard',['unapproved','drain','already_sent','question'])
def test_contact_action_never_grants_approval(client,guard):
    s,jid=research_pick(client)
    if guard=='unapproved':s.execute('UPDATE batch_item SET approved=0 WHERE job_id=?',(jid,))
    if guard=='drain':s.set('application_drain',{'enabled':True})
    if guard=='already_sent':s.update_job(jid,submission_state='pending',status='uncertain')
    if guard=='question':s.task('browser','Question','',jid,details={'question':'Which city?'})
    for action in ('release','retry'):
        client.post(f'/api/jobs/{jid}/networking/{action}',json={'expected_state':'blocked'})
    assert dashboard(s)['state']=='finished' and s.get('preferences')['paused']
    assert not s.claim(('apply',))


def test_manual_degree_question_uses_posting_and_real_dropdown_choices(client,monkeypatch):
    s=client.app.state.store
    setup(s)
    description="Required: bachelor's degree. Preferred: cloud certification."
    jid,_=s.upsert_job(dict(posting(5),status='needs_you',description=description))
    base=f'/api/jobs/{jid}/'
    question='Have you completed the education required for full-time employment, including coursework for certifications (like the CPA exam)?'
    evidence={'source':'resume:1','text':'Bachelor of Science in Computer Science, completed 2023'}
    monkeypatch.setattr('app.knowledge.search',lambda *args,**kwargs:{'evidence':[evidence]})
    model=AsyncMock(return_value={'answerable':True,'answer':'Yes','sources':['resume:1'],'missing_detail':''})
    monkeypatch.setattr(client.app.state.ai,'decide',model)

    def draft(text):
        return client.post(base+'draft-answer',json={'question':text}).json()
    pasted=f'{question}*\n\nOptions\n\n{question}*'
    assert draft(pasted)['answer']=='Yes'
    payload=model.await_args.args[2]
    assert payload['question']==question
    assert payload['job_context']['description']==description
    assert payload['job_context']['options']==[]
    choices=f'{pasted}\nSelect One\nYES\nNO'
    assert draft(choices)['answer']=='YES'
    assert model.await_args.args[2]['job_context']['options']==['YES','NO']
    assert not draft(question+'\nOptions:\nEnrolled\nGraduated')['answer']
    model.return_value={'answerable':False,'answer':'','sources':[],'missing_detail':'Have you completed the required accounting credits?'}
    missing=draft('Have you completed all accounting credits for CPA eligibility?')
    assert not missing['answer'] and 'accounting credits' in missing['source']
    assert not s.job(jid)['answers']
    assert client.post(base+'record-answer',json={'question':choices,'answer':'YES'}).is_success
    assert draft(question)['recorded']
    assert draft(question+'*\n\n'+question+'*')['previous']=='YES'
    assert draft(question+'\nOptions\nYes\nNo')['answer']=='Yes'
    assert list(s.job(jid)['answers'])==[question]
    # Before the parser, a duplicate label became part of the stored key.
    from app.store import dump
    legacy={pasted.rstrip('*'):s.job(jid)['answers'][question]}
    s.execute('UPDATE job SET answers=? WHERE id=?',(dump(legacy),jid))
    assert draft(question)['previous']=='YES'
    edit={'question':pasted,'answer':'No','previous':'stale'}
    assert not client.post(base+'record-answer',json=edit).is_success
    assert client.post(base+'record-answer',json=dict(edit,previous='YES')).is_success
    assert list(s.job(jid)['answers'])==[question]
    assert not s.one("SELECT 1 FROM run WHERE kind='apply'")
    assert s.get('preferences')['paused']


def test_retry_finished_agent_issue_is_scoped_and_rejects_repeat(client):
    s=client.app.state.store
    setup(s)
    start(s)
    jid=candidate(s,1)
    other=candidate(s,2)
    tick(s)
    approve(s,[jid,other])
    sessions.action(s,'finish',{'id':dashboard(s)['id']})
    s.update_job(jid,status='needs_you')
    s.task('browser','Issue','',jid,details={'question':'','intervention':'retry'})
    route='/api/jobs/'+jid
    assert client.get(route).json()['can_retry']
    s.update_job(jid,submission_state='pending')
    assert not client.get(route).json()['can_retry']
    assert client.post(route+'/resume',json={}).status_code==400
    s.update_job(jid,submission_state='none')
    assert client.post(route+'/resume',json={}).status_code==200
    assert client.post(route+'/resume',json={}).status_code==400
    assert s.rows(sessions.MEMBERS)==[{'job_id':jid}]
    assert not s.get('preferences')['paused']

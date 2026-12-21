import json
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.matching import evaluate
from app.profile import Profile
from app.store import now, uid
from app.answers import current_answers,record
from test_core import client, store


def fit_result(**changes):
    return {
        'score':90,'decision':'match','summary':'Backend work fits the candidate',
        'reasons':['Production database ownership'],'concerns':['Hours and employment details omitted'],
        'remote':'yes','eligible_location':'yes','full_time':'unclear',
        'hours':'Not specified','hours_compatible':'unclear','on_call':'Not specified',
        'travel':'Not specified','seniority':'Engineer I','benefits':'Not specified',
        'salary_min':None,'salary_max':None,'currency':'USD','salary_period':'year',
        'evidence':['Remote US'],'missing_facts':['Hours','Benefits','Full-time wording'],**changes,
    }


@pytest.mark.asyncio
@pytest.mark.parametrize('allowed,changes,expected',[
    (False,{},'review'),(True,{},'matched'),
    (True,{'remote':'unclear'},'review'),(True,{'eligible_location':'unclear'},'review'),
    (True,{'remote':'no'},'skipped'),(True,{'eligible_location':'no'},'skipped'),
    (True,{'full_time':'no'},'skipped'),(True,{'hours_compatible':'no'},'skipped'),
    (True,{'salary_max':90000},'review'),
    (True,{'remote':'no','salary_max':90000},'skipped'),
    (True,{'score':65},'review'),
    (True,{'decision':'review','summary':'Essential candidate qualification is unconfirmed'},'review'),
])
async def test_missing_terms_policy_preserves_real_gates(store,allowed,changes,expected):
    store.set('profile',Profile(apply_with_missing_terms=allowed,auto_submit=True,salary_preferred_min=95000).model_dump())
    store.set('preferences',{'paused':False,'min_score':75})
    jid,_=store.upsert_job({'title':'Backend Engineer','company':'Example','status':'review'})
    tid=store.task('review','Review this match','Old reason',jid)
    ai=SimpleNamespace(decide=AsyncMock(return_value=fit_result(**changes)))
    await evaluate(store,ai,jid)
    job=store.job(jid)
    assert job['status']==expected
    assert job['requirements']['benefits']=='Not specified'
    assert job['fit']['missing_facts']==['Hours','Benefits','Full-time wording']
    queued=store.rows("SELECT * FROM run WHERE kind='apply' AND state='queued'")
    assert bool(queued)==(expected=='matched')
    task=store.one('SELECT * FROM task WHERE id=?',(tid,))
    assert task['state']==('open' if expected=='review' else 'done')
    if expected=='review': assert task['body']==job['fit']['summary']


def test_profile_distinguishes_missing_eligibility_from_explicit_answers(client):
    profile=client.get('/api/state').json()['profile']
    assert all(profile[k]=='' for k in ('city','region','country','salary_statement'))
    assert all(profile[k] is None for k in ('citizen','authorized_us','needs_sponsorship'))
    profile.update(city='Salem',region='Oregon',country='United States',
                   citizen=False,authorized_us=True,needs_sponsorship=False)
    assert client.put('/api/profile',json=profile).status_code==200
    assert client.get('/api/state').json()['profile']==profile


def test_missing_terms_setting_survives_profile_save(client):
    profile=client.get('/api/state').json()['profile']
    assert profile['apply_with_missing_terms'] is False
    profile['apply_with_missing_terms']=True
    assert client.put('/api/profile',json=profile).status_code==200
    assert client.get('/api/state').json()['profile']['apply_with_missing_terms'] is True


def test_status_totals_keep_archived_jobs_separate(client):
    store=client.app.state.store
    for company,status,archived in [('A','review',0),('B','review',0),('C','skipped',0),('D','applied',1)]:
        store.upsert_job({'title':'Backend Engineer','company':company,'status':status,'archived':archived})
    counts=client.get('/api/state').json()['counts']
    assert {(c['status'],c['archived']):c['count'] for c in counts}=={('review',0):2,('skipped',0):1,('applied',1):1}


def test_application_order_defaults_to_newest_with_optional_score_sort(client):
    store=client.app.state.store
    for company,score,stamp,status in [
        ('Not evaluated',None,600,'discovered'),('Low',20,500,'review'),
        ('Zero',0,400,'skipped'),('High old',90,100,'review'),('High recent',90,200,'review'),
    ]:
        jid,_=store.upsert_job({'title':'Backend Engineer','company':company,'status':status})
        store.update_job(jid,fit={} if score is None else {'score':score})
        store.execute('UPDATE job SET created_at=?,updated_at=? WHERE id=?',(stamp,stamp,jid))
    assert [j['company'] for j in client.get('/api/jobs').json()]==['Not evaluated','Low','Zero','High recent','High old']
    assert [j['company'] for j in client.get('/api/jobs',params={'sort':'score'}).json()]==['High recent','High old','Low','Zero','Not evaluated']
    assert [j['company'] for j in client.get('/api/jobs',params={'status':'review','sort':'score'}).json()]==['High recent','High old','Low']
    # Applying an older discovery brings it to the top; routine edits do not.
    store.execute("UPDATE job SET applied_at=700,status='applied' WHERE company='High old'")
    store.execute("UPDATE job SET updated_at=999 WHERE company='Zero'")
    assert [j['company'] for j in client.get('/api/jobs').json()]==['High old','Not evaluated','Low','Zero','High recent']
    assert client.get('/api/jobs',params={'sort':'invalid'}).status_code==400


def test_workflow_groups_distinguish_answers_technical_issues_and_outcomes(client):
    store=client.app.state.store
    for status in ('discovered','review','matched','applying','needs_you','applied','interview','skipped','rejected'):
        jid,_=store.upsert_job({'title':'Backend Engineer','company':status,'status':status})
        if status=='review': store.update_job(jid,fit={'score':70})
    blocked,_=store.upsert_job({'title':'Backend Engineer','company':'Old label','status':'review'})
    store.task('browser','Answer needed','Education start date',blocked,details={'question':'When did you start college?'})
    groups={r['name']:r['count'] for r in client.get('/api/state').json()['groups']}
    assert groups=={'unscored':1,'review':1,'ready':1,'applying':1,'agent_issue':1,'needs_input':1,'applied':1,'interviews':1,'skipped':1,'rejected':1}
    jobs=client.get('/api/jobs',params={'group':'needs_input'}).json()
    assert [j['id'] for j in jobs]==[blocked]
    assert jobs[0]['blocker']=='When did you start college?'
    assert client.post('/api/jobs/'+blocked+'/evaluate').status_code==400


def test_rewrite_waits_for_approval_before_saving_and_queueing(client):
    store=client.app.state.store
    jid,_=store.upsert_job({'title':'Backend Engineer','company':'Example','status':'needs_you'})
    other,_=store.upsert_job({'title':'Backend Engineer','company':'Other','status':'needs_you'})
    question='What month and year did you start at Virginia Tech?'
    tid=store.task('browser','Answer needed','Education start date',jid,details={'question':question})
    other_task=store.task('browser','Other question','Other question',other,details={'question':'Other question'})
    rid=store.enqueue('evaluate',jid)
    value='yeah I started in august 2021'
    cleaned='I started in August 2021.'
    client.app.state.ai.decide=AsyncMock(return_value={'answer':cleaned})
    response=client.post('/api/tasks/'+tid+'/answer',json={'question':question,'answer':value})
    assert response.status_code==200,response.text
    assert response.json()['preparing']
    assert not store.rows('SELECT * FROM answer')
    from app.workflow import process_saved_answer
    pending=store.one("SELECT payload FROM run WHERE kind='answer'")
    asyncio.run(process_saved_answer(store,client.app.state.ai,json.loads(pending['payload'])))
    preview=json.loads(store.one('SELECT details FROM task WHERE id=?',(tid,))['details'])['answer_submission']
    assert preview['state']=='preview' and preview['draft']==cleaned and preview['value']==value
    assert not store.rows('SELECT * FROM answer') and not store.rows("SELECT * FROM run WHERE kind='apply'")
    assert not store.get('question_resolution:'+jid)
    assert client.post('/api/jobs/'+jid+'/resume').status_code==400
    for bad in ({'approve':True,'preview_token':'stale'},{'approve':True},{}):
        assert client.post('/api/tasks/'+tid+'/answer',json={'question':question,'answer':'No',**bad}).status_code==400
    assert not store.rows('SELECT * FROM answer')
    approval={'question':question,'answer':cleaned,'approve':True,'preview_token':preview['token']}
    assert client.post('/api/tasks/'+tid+'/answer',json=approval).is_success
    assert client.post('/api/tasks/'+tid+'/answer',json=approval).status_code==400
    client.app.state.ai.decide.assert_awaited_once()
    assert store.one('SELECT answer FROM answer WHERE question=?',(question,))['answer']==cleaned
    args=client.app.state.ai.decide.call_args.args
    assert args[0]=='answer_cleanup' and args[2]=={'question':question,'original_answer':value}
    event=json.loads(store.one("SELECT details FROM event WHERE kind='answer' AND job_id=?",(jid,))['details'])
    assert event=={'question':question,'answer':cleaned,'original_answer':value}
    assert store.job(jid)['status']=='matched' and store.job(jid)['fit']['manual_approved']
    assert store.one('SELECT state FROM run WHERE id=?',(rid,))['state']=='cancelled'
    assert store.one("SELECT count(*) n FROM run WHERE kind='apply' AND job_id=?",(jid,))['n']==1
    assert store.one('SELECT state FROM task WHERE id=?',(other_task,))['state']=='open'
    assert client.post('/api/tasks/'+tid+'/answer',json={'question':question,'answer':value}).status_code==400
    assert not store.rows('SELECT * FROM usage')


@pytest.mark.parametrize('change',['question','stopped','empty','options'])
def test_cleanup_failure_or_stale_task_never_saves_or_queues(client,change):
    store=client.app.state.store
    jid,_=store.upsert_job({'company':'Example','title':'Engineer','status':'needs_you'})
    question='Have you used Go?'
    tid=store.task('browser','Answer needed',question,jid,details={'question':question})
    async def clean(*args):
        if change=='question':store.execute('UPDATE task SET details=? WHERE id=?',(json.dumps({'question':'Different?'}),tid))
        elif change=='stopped':store.update_job(jid,status='skipped')
        elif change=='options':store.execute('UPDATE task SET details=? WHERE id=?',(json.dumps({'question':question,'options':['Yes','No']}),tid))
        return {'answer':'' if change=='empty' else 'I have not used Go.'}
    client.app.state.ai.decide=AsyncMock(side_effect=clean)
    response=client.post('/api/tasks/'+tid+'/answer',json={'question':question,'answer':'nah never used go'})
    assert response.status_code==200,response.text
    from app.workflow import process_saved_answer
    pending=store.one("SELECT payload FROM run WHERE kind='answer'")
    asyncio.run(process_saved_answer(store,client.app.state.ai,json.loads(pending['payload'])))
    assert not store.rows('SELECT * FROM answer') and not store.rows("SELECT * FROM run WHERE kind='apply'")
    details=json.loads(store.one('SELECT details FROM task WHERE id=?',(tid,))['details'])
    if change in ('empty','stopped'):assert details['answer_submission']['state']=='failed'
    else:assert 'answer_submission' not in details # Do not overwrite a replacement question.
    assert store.one("SELECT details FROM event WHERE kind='answer_received'")


def test_answer_rejects_stale_question_and_stopped_application(client):
    store=client.app.state.store
    jid,_=store.upsert_job({'title':'Backend Engineer','company':'Example','status':'needs_you'})
    tid=store.task('browser','Answer needed','Date',jid,details={'question':'Start date?'})
    assert client.post('/api/tasks/'+tid+'/answer',json={'question':'Different question','answer':'August 2021'}).status_code==400
    store.update_job(jid,status='skipped')
    assert client.post('/api/tasks/'+tid+'/answer',json={'question':'Start date?','answer':'August 2021'}).status_code==400
    assert not store.rows('SELECT * FROM answer')


def test_application_answer_duplicates_show_latest_without_rewriting_history(client):
    store=client.app.state.store
    jid,_=store.upsert_job({'company':'Example','title':'Engineer'})
    original={'Why this company?':{'value':'Earlier draft','at':1},'Why this company? *':{'value':'Final draft','at':3},'WHY THIS COMPANY':{'value':'Middle draft','at':2},'Go experience?':{'value':'None','at':1},'Python experience?':{'value':'None','at':1}}
    store.update_job(jid,answers=original)
    answers=client.get('/api/jobs/'+jid).json()['answers']
    assert len(answers)==3
    assert answers['Why this company?']['value']=='Final draft'
    assert store.job(jid)['answers']==original
    first=record({},'How many companies?','One',[],1,field_key='employer#company-count')
    second=record(first,'Companies since graduation*','Two',[],2,field_key='employer#company-count')
    assert list(second)==['Companies since graduation']
    assert second['Companies since graduation']['value']=='Two'
    assert len(current_answers({'Current title':{'value':'Engineer'},'Previous title':{'value':'Engineer'}}))==2


@pytest.mark.parametrize('multiple,answer,expected',[(False,'No','No'),(True,['Python','SQL'],'Python\nSQL')])
def test_choice_answer_uses_only_the_employers_options(client,multiple,answer,expected):
    store=client.app.state.store
    client.app.state.ai.decide=AsyncMock(side_effect=AssertionError('Multiple-choice answers must bypass cleanup'))
    jid,_=store.upsert_job({'title':'Engineer','company':'Example','status':'needs_you'})
    question='Which languages have you used?' if multiple else 'Have you worked here before?'
    tid=store.task('browser','Answer needed',question,jid,details={'question':question,'options':['Python','SQL','Go'] if multiple else ['Yes','No'],'multiple':multiple})
    bad=client.post('/api/tasks/'+tid+'/answer',json={'question':question,'answer':['Invented'] if multiple else 'Invented'})
    assert bad.status_code==400
    assert not store.rows('SELECT * FROM answer')
    good=client.post('/api/tasks/'+tid+'/answer',json={'question':question,'answer':answer})
    assert good.status_code==200
    assert store.one('SELECT answer FROM answer WHERE question=?',(question,))['answer']==expected
    assert store.job(jid)['status']=='matched'
    client.app.state.ai.decide.assert_not_awaited()


def test_no_manual_browser_routes_are_exposed(client):
    assert not any(route.path.startswith('/api/browser') for route in client.app.routes)


def test_delayed_application_retry_explains_no_answer_is_needed(client):
    store=client.app.state.store
    store.set('preferences',{'paused':False})
    jid,_=store.upsert_job({'title':'Engineer','company':'Example','status':'queued'})
    rid=store.enqueue('apply',jid,delay=60)
    store.execute('UPDATE run SET error=? WHERE id=?',('Temporary AI interruption',rid))
    job=client.get('/api/jobs/'+jid).json()
    assert job['workflow_group']=='applying'
    assert job['queue']['message']=='Temporary agent error. Retrying automatically; no answer needed.'
    assert job['queue']['resume_at']>now()
    assert not job['tasks']


def test_queued_evaluation_explains_limit_without_spending_call(client):
    store=client.app.state.store
    store.set('preferences',{'paused':False,'daily_match_limit':1})
    store.execute('INSERT INTO usage VALUES(?,?,?,?,?,?,?,?,?)',(uid(),'fixture','fixture','match',1,1,0,None,now()))
    jid,_=store.upsert_job({'title':'Backend Engineer','company':'Example'})
    response=client.post('/api/jobs/'+jid+'/evaluate').json()
    assert 'daily evaluation limit reached' in response['message']
    assert response['resume_at']>now()
    assert store.one('SELECT count(*) n FROM usage')['n']==1
    job=client.get('/api/jobs/'+jid).json()
    assert job['status']=='saved' and job['workflow_group']=='scoring'
    assert job['evaluation']['state']=='queued'
    assert 'daily evaluation limit' in job['evaluation']['message']
    assert client.get('/api/jobs').json()[0]['evaluation']==job['evaluation']
    assert not client.get('/api/state').json()['tasks']
    store.update_job(jid,status='review',fit={'score':82})
    job=client.get('/api/jobs/'+jid).json()
    assert job['evaluation']['previous_score']==82
    assert job['evaluation']['message'].startswith('Re-scoring queued')


def test_resume_does_not_reset_daily_limits(client,monkeypatch):
    monkeypatch.setattr('app.api.readiness',lambda store:[{'ok':True,'label':'Ready'}])
    store=client.app.state.store
    store.set('preferences',{'paused':True,'daily_match_limit':1})
    store.execute('INSERT INTO usage VALUES(?,?,?,?,?,?,?,?,?)',(uid(),'fixture','fixture','match',1,1,0,None,now()))
    assert client.post('/api/worker/start').status_code==200
    jid,_=store.upsert_job({'title':'Engineer','company':'Example'})
    response=client.post('/api/jobs/'+jid+'/evaluate').json()
    assert 'daily evaluation limit reached' in response['message']
    assert client.get('/api/state').json()['capacity']['evaluations']==1


@pytest.mark.asyncio
async def test_reevaluation_only_requests_review_after_the_result_needs_a_decision(client):
    store=client.app.state.store
    store.set('profile',Profile(apply_with_missing_terms=True,auto_submit=True).model_dump())
    store.set('preferences',{'paused':False})
    jid,_=store.upsert_job({'title':'Backend Engineer','company':'Example','status':'review'})
    store.task('review','Review this match','Previous evaluation',jid)
    response=client.post('/api/jobs/'+jid+'/evaluate')
    assert response.status_code==200
    assert store.job(jid)['status']=='saved'
    assert not client.get('/api/state').json()['tasks']
    run=store.claim()
    assert run['kind']=='evaluate' and run['job_id']==jid and run['priority']==-10
    assert client.get('/api/jobs/'+jid).json()['evaluation']['message']=='Evaluating fit now.'
    await evaluate(store,SimpleNamespace(decide=AsyncMock(return_value=fit_result())),jid)
    assert store.job(jid)['status']=='matched'
    assert store.one("SELECT count(*) n FROM run WHERE kind='apply'")['n']==1


def test_skipped_job_requires_explicit_reopening_before_more_work(client):
    store=client.app.state.store
    jid,_=store.upsert_job({'title':'Backend Engineer','company':'Example','status':'skipped'})
    for action in ('evaluate','approve'):
        assert client.post('/api/jobs/'+jid+'/'+action).status_code==400
    assert not store.rows('SELECT * FROM run')
    assert store.job(jid)['status']=='skipped'


def test_legacy_queued_fit_check_is_not_a_review_reminder(client):
    store=client.app.state.store
    jid,_=store.upsert_job({'title':'Backend Engineer','company':'Example','status':'review'})
    store.task('review','Review this match','Old evaluation',jid)
    rid=store.enqueue('evaluate',jid)
    assert not client.get('/api/state').json()['tasks']
    assert client.get('/api/jobs/'+jid).json()['evaluation']['state']=='queued'
    store.finish(rid)
    assert len(client.get('/api/state').json()['tasks'])==1


def test_reevaluation_stops_queued_manual_approval_and_rejects_submitted_jobs(client):
    store=client.app.state.store
    jid,_=store.upsert_job({'title':'Backend Engineer','company':'Example','status':'matched'})
    store.update_job(jid,fit={'manual_approved':True,'approved_at':now()})
    rid=store.enqueue('apply',jid)
    assert client.post('/api/jobs/'+jid+'/evaluate').status_code==200
    assert store.one('SELECT state FROM run WHERE id=?',(rid,))['state']=='cancelled'
    assert not store.job(jid)['fit'].get('manual_approved')
    store.update_job(jid,status='applied',submission_state='manual')
    assert client.post('/api/jobs/'+jid+'/evaluate').status_code==400


@pytest.mark.asyncio
async def test_skip_during_evaluation_still_wins(store):
    store.set('profile',Profile(apply_with_missing_terms=True).model_dump())
    jid,_=store.upsert_job({'title':'Backend Engineer','company':'Example','status':'review'})
    async def decide(*args):
        store.update_job(jid,status='skipped')
        return fit_result()
    await evaluate(store,SimpleNamespace(decide=decide),jid)
    assert store.job(jid)['status']=='skipped'
    assert not store.rows("SELECT * FROM run WHERE kind='apply'")


def test_reminders_do_not_change_job_or_interview_deadline(client):
    store=client.app.state.store
    jid,_=store.upsert_job({'title':'Backend Engineer','company':'Example','status':'review'})
    due=now()+3600
    tid=store.task('interview','Pick an interview time','Reply to recruiter',jid,due=due,details={'message_id':'message-1'})
    assert client.post('/api/tasks/'+tid,json={'action':'snooze'}).status_code==400
    task=next(t for t in client.get('/api/state').json()['tasks'] if t['id']==tid)
    assert task['due']==due and task['details']['message_id']=='message-1'
    assert 'snoozed_until' not in task['details']
    assert client.post('/api/tasks/'+tid,json={'action':'unsnooze'}).status_code==400
    details=json.loads(store.one('SELECT details FROM task WHERE id=?',(tid,))['details'])
    assert details=={'message_id':'message-1'}
    assert client.post('/api/tasks/'+tid,json={'action':'done'}).status_code==200
    assert not client.get('/api/state').json()['tasks']
    assert store.job(jid)['status']=='review' and store.job(jid)['submission_state']=='none'
    assert not store.rows('SELECT * FROM run')


@pytest.mark.parametrize('action',['skip'])
def test_stopping_job_clears_its_application_reminders(client,action):
    store=client.app.state.store
    jid,_=store.upsert_job({'title':'Backend Engineer','company':'Example','status':'review'})
    store.task('review','Review this match','Check concerns',jid)
    rid=store.enqueue('apply',jid)
    assert client.post('/api/jobs/'+jid+'/'+action).status_code==200
    assert not store.rows("SELECT * FROM task WHERE job_id=? AND state='open'",(jid,))
    assert store.one('SELECT state FROM run WHERE id=?',(rid,))['state']=='cancelled'
    assert store.job(jid)['submission_state']=='none'


@pytest.mark.parametrize('status',['matched','applying','needs_you'])
def test_active_application_must_be_stopped_before_archiving(client,status):
    store=client.app.state.store
    jid,_=store.upsert_job({'company':'Active','title':'Engineer','status':status})
    run=store.enqueue('apply',jid)
    assert client.post('/api/jobs/'+jid+'/archive').status_code==400
    assert client.post('/api/jobs/'+jid+'/stop').status_code==200
    assert store.job(jid)['status']=='skipped'
    assert store.one('SELECT state FROM run WHERE id=?',(run,))['state']=='cancelled'
    assert client.post('/api/jobs/'+jid+'/archive').status_code==400


@pytest.mark.parametrize('state',['pending','confirmed','manual'])
def test_stop_cannot_overwrite_a_submission_in_flight_or_sent(client,state):
    store=client.app.state.store
    jid,_=store.upsert_job({'company':'Sent','title':'Engineer','status':'applying' if state=='pending' else 'applied','submission_state':state})
    for action in ('stop','skip'):
        assert client.post('/api/jobs/'+jid+'/'+action).status_code==400
    assert store.job(jid)['submission_state']==state


def test_confirmation_watch_is_progress_until_five_minutes_pass(client):
    store=client.app.state.store
    jid,_=store.upsert_job({'company':'Waiting','title':'Engineer','status':'uncertain','submission_state':'pending'})
    store.event('submitting','Attempt started',jid)
    tid=store.task('submission_uncertain','Check confirmation','No receipt yet',jid)
    assert client.get('/api/jobs/'+jid).json()['workflow_group']=='unconfirmed'
    assert tid not in {t['id'] for t in client.get('/api/state').json()['tasks']}
    store.execute("UPDATE event SET created_at=? WHERE job_id=? AND kind='submitting'",(now()-301,jid))
    assert client.get('/api/jobs/'+jid).json()['workflow_group']=='unconfirmed'
    assert tid in {t['id'] for t in client.get('/api/state').json()['tasks']}

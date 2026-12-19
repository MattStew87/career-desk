import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app import answers, compensation, discovery, knowledge, matching, sessions
from app.browser import BrowserRunner
from app.profile import Profile
from app.sessions.engine import dashboard
from test_core import client, store
from test_daily_sessions import approve, candidate, posting, setup, start, tick
from test_review_selection import flagged_roles
from test_workflow import fit_result


DEMO_TARGET={'salary_target_low':118000,'salary_target_high':132000,'salary_default':125000}
DEMO_POLICY={'salary_min':80000,'salary_preferred_min':100000,**DEMO_TARGET}


@pytest.mark.asyncio
@pytest.mark.parametrize('maximum,band,state',[
    (79999,'below_minimum','skipped'),(80000,'selective','review'),(99999,'selective','review'),
    (100000,'acceptable','matched'),(117999,'acceptable','matched'),(118000,'target','matched'),
    (132000,'target','matched'),(132001,'above_target','matched'),(None,'undisclosed','matched'),
])
async def test_pay_ceiling_gates_preserve_fit_score(store,maximum,band,state):
    store.set('profile',Profile(**DEMO_POLICY,volume_mode=True,apply_with_missing_terms=True).model_dump())
    jid,_=store.upsert_job(dict(posting(1),salary_min=None))
    ai=SimpleNamespace(decide=AsyncMock(return_value=fit_result(salary_max=maximum)))
    await matching.evaluate(store,ai,jid)
    job=store.job(jid)
    assert job['status']==state and job['fit']['pay_band']==band
    assert job['fit']['score']==90
    if state=='review':
        assert compensation.SELECTIVE in json.loads(store.one("SELECT details FROM task WHERE kind='review'")['details'])['concerns']
    assert 'salary_min' not in ai.decide.call_args.args[2]['profile']


def test_discovery_screen_and_units():
    profile=Profile(**DEMO_POLICY).model_dump()
    annual=lambda period: discovery.salary_from_json({'currency':'USD','value':{'minValue':55,'maxValue':65,'unitText':period}})
    assert matching.hard_exclusion(dict(posting(1),**annual('YEAR')),profile)==compensation.EXCLUDED
    for pay in (annual('HOUR'),annual(''),{'salary_min':65000},{'salary_max':70000,'currency':'CAD'},
                {'salary_min':55000,'salary_max':97500},{'salary_max':None}):
        assert not matching.hard_exclusion(dict(posting(1),**pay),profile)
    result=fit_result(salary_max=65)
    compensation.published(annual('HOUR'),result)
    assert compensation.band(result,profile)=='undisclosed'
    assert compensation.desired(result,Profile(**DEMO_POLICY)) is None


def test_missing_expectations_cannot_be_inferred_from_posted_pay():
    job={'salary_min':65000,'salary_max':95000}
    question='Desired annual base salary'
    profile=Profile()
    assert compensation.band(job,profile.model_dump())=='unconfigured'
    assert compensation.desired(job,profile) is None
    assert compensation.statement(profile) is None
    assert compensation.form_answer(question,job,profile,numeric=True) is None
    assert compensation.form_answer(question,job,Profile(salary_default=85000,salary_target_low=80000)) is None
    target=Profile(salary_target_low=80000,salary_target_high=90000)
    assert compensation.form_answer(question,job,target,numeric=True) is None
    assert '$80,000–$90,000' in compensation.form_answer(question,job,target)


def test_private_thresholds_can_be_saved_without_form_answers(client):
    profile={'salary_min':60000,'salary_preferred_min':75000}
    assert client.put('/api/profile',json=profile).status_code==200
    saved=client.get('/api/state').json()['profile']
    assert compensation.band({'salary_max':70000},saved)=='selective'
    assert compensation.statement(Profile(**saved)) is None
    assert client.put('/api/profile',json=dict(profile,salary_target_low=65000,salary_target_high=90000)).status_code==400
    assert client.put('/api/profile',json=dict(profile,salary_target_low=95000,salary_target_high=90000)).status_code==400


def test_previous_review_cannot_override_exclusion(store):
    first,second,_=flagged_roles(store)
    store.set('profile',{**store.get('profile',{}),**DEMO_POLICY})
    store.update_job(second,salary_max=79999)
    with pytest.raises(ValueError):
        sessions.action(store,'approve_review',{'id':dashboard(store)['id'],'jobs':[first,second]})
    assert store.job(first)['status']=='review' and store.job(second)['status']=='review'
    assert dashboard(store)['state']=='finished'


@pytest.mark.asyncio
async def test_per_job_numeric_answer_and_private_context(store):
    profile=Profile(salary_min=82001,salary_preferred_min=99001,**DEMO_TARGET)
    store.set('profile',profile.model_dump())
    question='Desired annual base salary'
    answers.save_clean(store,question,'82001')
    jid,_=store.upsert_job(dict(posting(1),salary_max=111000))
    runner=BrowserRunner(store,None,None)
    control={'id':'a','label':question,'type':'number','tag':'input','value':'','disabled':False}
    page={'controls':[control]}
    context=runner.candidate_context(store.job(jid),profile,page)
    assert context['desired_salary']==111000 and '118,000' in context['salary_statement']
    assert not any(private in json.dumps(context) for private in ('82001','99001'))
    runner.action=AsyncMock()
    assert await runner.fill_known(jid,page,profile)
    assert runner.action.call_args.args[1]['value']=='111000'
    assert compensation.desired({'salary_min':145000},profile)==145000
    assert compensation.desired({},profile)==125000
    assert compensation.desired({'currency':'EUR','salary_max':88000},profile) is None
    assert not await knowledge.supported_answer(store,None,jid,'What was your last salary?',{},{})


def test_manual_form_distinguishes_number_from_negotiation(client):
    s=client.app.state.store
    setup(s)
    s.set('profile',{**s.get('profile'),**DEMO_TARGET})
    jid,_=s.upsert_job(dict(posting(3),status='needs_you',salary_max=110000))
    def draft(question):
        return client.post(f'/api/jobs/{jid}/draft-answer',json={'question':question}).json()['answer']
    assert draft('What is your desired salary? Numbers only')=='110000'
    assert '$118,000–$132,000' in draft('What are your salary expectations?')
    assert not draft('What is your minimum salary?')
    assert not draft('What is your desired total compensation?')
    assert not s.job(jid)['answers'] and not s.rows("SELECT * FROM run WHERE kind='apply'")


def test_pay_change_after_grading_requires_separate_review(store):
    setup(store)
    start(store)
    jid=candidate(store,1)
    store.update_job(jid,salary_max=110000)
    tick(store)
    store.set('profile',{**store.get('profile',{}),'salary_preferred_min':115000})
    assert dashboard(store)['items'][0]['pay_band']=='selective'
    approve(store,[jid])
    assert store.job(jid)['status']=='review'
    assert not store.one("SELECT id FROM run WHERE kind='apply'")

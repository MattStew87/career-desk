import json
from unittest.mock import AsyncMock
import pytest
from test_core import store,client
from app import answers,knowledge,networking as n,networking_score
from app.store import now,uid


def seed_answer(store,q,a):
    aid=uid();store.execute('INSERT INTO answer VALUES(?,?,?,?,?)',(aid,q,a,'user',now()));return aid


def test_duplicate_wording_preserves_history_and_search(store):
    q1='What experience have you had working remotely or asynchronously, and what practices worked well or challenges did you face?'
    q2='What experience have you had working asynchronously or remotely, and what practices worked well and challenges did you face?'
    a='I worked across time zones and wrote clear handoff notes for teammates.'
    ids=[seed_answer(store,q,a) for q in (q1,q2)]
    assert answers.consolidate(store)==1
    assert len(store.rows('SELECT * FROM answer'))==2
    assert len(store.rows("SELECT * FROM answer_review WHERE state='superseded'"))==1
    result=knowledge.search(store,'Describe your remote work and asynchronous collaboration experience')
    assert any(a in e['text'] for e in result['evidence'])
    old=store.one("SELECT a.* FROM answer a JOIN answer_review r ON r.answer_id=a.id WHERE r.state='superseded'")
    canonical=answers.save_clean(store,old['question'],'Updated supported remote work answer.')
    assert canonical!=old['id']
    assert store.one('SELECT answer FROM answer WHERE id=?',(old['id'],))['answer']==a
    assert store.rows('SELECT * FROM answer_revision')
    assert any('Updated supported' in e['text'] for e in knowledge.search(store,'remote work')['evidence'])


def test_equal_short_answers_and_conflicting_answers_stay_separate(store):
    for q in ('Do you need sponsorship?','Have you worked for Example?'):seed_answer(store,q,'No')
    seed_answer(store,'Do you need sponsorship? *','Yes')
    assert answers.consolidate(store)==0


@pytest.mark.parametrize('company',['Example','Example Corp.'])
def test_referral_always_holds_without_research_even_when_feature_disabled(store,company):
    store.set('employer_referrals',{'example':'Existing contact referral'})
    store.set('networking_installed',False)
    jid,_=store.upsert_job({'company':company,'title':'Engineer'})
    assert store.one('SELECT state FROM networking_job')['state']=='held'
    assert not n.ensure(store,jid)
    assert not n.qualifies_for_hold(store,store.job(jid))
    assert not store.rows('SELECT * FROM research_run')
    assert not store.rows('SELECT * FROM run')
    assert n.job_info(store,jid)['referral_label']=='Existing contact referral'
    n.release(store,jid)
    assert not store.rows('SELECT * FROM run') # unscored cannot apply
    store.update_job(jid,status='matched',fit={'decision':'match','networking':{'score':1}})
    assert n.ensure(store,jid)


@pytest.mark.asyncio
async def test_referral_skips_scoring_and_does_not_auto_release(store):
    store.set('employer_referrals',{'example':'Existing contact referral'})
    jid,_=store.upsert_job({'company':'Example','status':'matched','fit':json.dumps({'decision':'match','networking':{'score':1}})})
    ai=type('AI',(),{'decide':AsyncMock()})()
    await networking_score.backfill(store,ai,jid)
    ai.decide.assert_not_called()
    assert not n.ensure(store,jid)
    with pytest.raises(ValueError):n.retry(store,jid)
    assert not store.rows('SELECT * FROM research_run')


def test_original_rejected_application_never_reopened(store):
    store.set('employer_referrals',{'example':'Existing contact referral'})
    jid,_=store.upsert_job({'company':'Example','status':'rejected','submission_state':'manual'})
    assert not n.ensure(store,jid)
    assert not store.rows('SELECT * FROM networking_job')
    with pytest.raises(ValueError):n.release(store,jid)


def test_referral_gate_blocks_direct_submission_reservation(store):
    from app import company_policy
    store.set('employer_referrals',{'example':'Existing contact referral'})
    store.set('preferences',{'daily_volume_uncapped':True})
    jid,_=store.upsert_job({'company':'Example','status':'matched','fit':json.dumps({'decision':'match'})})
    assert not company_policy.check(store,jid,reserve=True)['allowed']
    assert not store.rows('SELECT * FROM company_slot')
    n.release(store,jid)
    assert company_policy.check(store,jid,reserve=True)['allowed']


@pytest.mark.parametrize('minimum',[75,80])
@pytest.mark.parametrize('offset,group',[(None,'unscored'),(-1,'review'),(0,'networking_hold'),(1,'networking_hold')])
def test_example_fit_threshold_and_category(store,minimum,offset,group):
    score=None if offset is None else minimum+offset
    from app import workflow,company_policy
    store.set('employer_referrals',{'example':'Existing contact referral'})
    store.set('employer_referral_min_scores',{'example':minimum})
    fit={'decision':'review',**({'score':score} if score is not None else {})}
    jid,_=store.upsert_job({'company':'Example','status':'review' if score is not None else 'saved','fit':json.dumps(fit)})
    assert store.one(f'SELECT {workflow.GROUP_SQL} g FROM job j WHERE j.id=?',(jid,))['g']==group
    assert not store.rows('SELECT * FROM research_run')
    assert not company_policy.check(store,jid,reserve=True)['allowed']
    if score is None or score<minimum:
        with pytest.raises(ValueError,match='score'):n.release(store,jid)
        assert not store.rows("SELECT * FROM task WHERE state='open' AND kind='networking'")
    else:
        assert n.job_info(store,jid)['referral_min_score']==minimum
        n.release(store,jid)
        assert not store.rows("SELECT * FROM run WHERE kind='apply'") # review still needs approval


def test_unscored_example_cannot_reuse_old_release(store):
    store.set('employer_referrals',{'example':'Existing contact referral'})
    jid,_=store.upsert_job({'company':'Example','status':'matched','fit':json.dumps({'decision':'match'})})
    n.release(store,jid)
    store.set('employer_referral_min_scores',{'example':80})
    assert not n.ensure(store,jid)
    assert store.one('SELECT state FROM networking_job')['state']=='awaiting_score'


@pytest.mark.asyncio
@pytest.mark.parametrize('score,status,group',[(79,'skipped','skipped'),(80,'matched','networking_hold')])
async def test_grading_routes_example_by_fit_score(store,score,status,group):
    from app import matching,workflow
    from app.profile import Profile
    from types import SimpleNamespace
    store.set('profile',Profile().model_dump())
    store.set('employer_referrals',{'example':'Existing contact referral'})
    store.set('employer_referral_min_scores',{'example':80})
    jid,_=store.upsert_job({'company':'Example','title':'Backend Engineer','status':'saved'})
    result={'score':score,'decision':'match','summary':'Backend fit','reasons':[],'concerns':[],'remote':'yes','eligible_location':'yes','full_time':'yes','hours':'9–5 Eastern','hours_compatible':'yes','on_call':'None','travel':'None','seniority':'Engineer','benefits':'Health coverage','salary_min':None,'salary_max':None,'currency':'USD','salary_period':'year','evidence':[],'missing_facts':[]}
    await matching.evaluate(store,SimpleNamespace(decide=AsyncMock(return_value=result)),jid)
    assert store.job(jid)['status']==status
    assert store.job(jid)['fit']['score']==score
    assert store.one(f'SELECT {workflow.GROUP_SQL} g FROM job j WHERE j.id=?',(jid,))['g']==group
    assert not store.rows("SELECT * FROM research_run")
    assert not store.rows("SELECT * FROM run WHERE kind='apply'")

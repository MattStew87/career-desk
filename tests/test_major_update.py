import json
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import AsyncMock
import pytest
from app import company_policy,knowledge,matching,early_discovery,answers
from app.store import Store,now,dump
from app.profile import Preferences,Profile
from app.workspace_gmail import WorkspaceGmail
from test_core import store,client
from test_workflow import fit_result


def job(store,title='Backend Engineer',company='Example',score=85):
    jid,_=store.upsert_job({'title':title,'company':company,'status':'matched'})
    store.update_job(jid,fit={'score':score});return jid


def test_employer_reservation_is_atomic_and_retry_reuses_slot(store):
    jobs=[job(store,'Engineer '+str(i),company='Example, Inc.' if i%2 else 'Example') for i in range(12)]
    with ThreadPoolExecutor(12) as pool:
        results=list(pool.map(lambda jid:company_policy.check(store,jid,reserve=True),jobs))
    assert sum(r['allowed'] for r in results)==10
    reserved=store.rows('SELECT job_id FROM company_slot')
    assert len(reserved)==10
    assert company_policy.check(store,reserved[0]['job_id'],reserve=True)['allowed']
    assert store.one('SELECT count(*) n FROM company_slot')['n']==10


def test_only_daily_company_cap_remains_and_legacy_override_cannot_bypass_it(store):
    a=job(store);b=job(store,'AI Engineer');c=job(store,'Database Engineer',score=50)
    store.set('preferences',{'company_cooldown_days':90,'company_monthly_limit':1})
    for jid,age in [(a,20),(b,10)]:store.execute('INSERT INTO company_slot VALUES(?,?,?)',(jid,'example',now()-age*86400))
    store.update_job(a,status='interview')
    assert company_policy.check(store,c,reserve=True)['allowed']
    for i in range(9):assert company_policy.check(store,job(store,'Other '+str(i)),reserve=True)['allowed']
    blocked=job(store,'Eleventh')
    store.execute('INSERT INTO company_override VALUES(?,?,?)',(blocked,'Old recruiter invitation',now()))
    gate=company_policy.check(store,blocked)
    assert not gate['allowed'] and gate['until']==company_policy.day_window(now())[1]


def test_company_cap_resets_at_eastern_midnight_and_handles_dst(store,monkeypatch):
    from datetime import datetime
    from zoneinfo import ZoneInfo
    stamp=datetime(2026,3,8,0,0,tzinfo=ZoneInfo('America/New_York')).timestamp()
    monkeypatch.setattr(company_policy,'now',lambda:stamp)
    start,end=company_policy.day_window(stamp)
    assert end-start==23*3600
    jobs=[job(store,'Engineer '+str(i)) for i in range(11)]
    for jid in jobs[:10]:assert company_policy.check(store,jid,reserve=True)['allowed']
    assert not company_policy.check(store,jobs[-1])['allowed']
    stamp=end
    assert company_policy.check(store,jobs[-1],reserve=True)['allowed']
    # A known-unsent retry from yesterday takes one slot today, not a lifetime exemption.
    assert company_policy.check(store,jobs[0],reserve=True)['allowed']
    assert store.one('SELECT count(*) n FROM company_slot WHERE created_at>=?',(end,))['n']==2


def test_daily_migration_releases_legacy_delays_but_preserves_pause_and_real_history(store):
    store.set('preferences',{'paused':True,'daily_limit':80,'company_cooldown_days':7,'company_monthly_limit':2})
    queued=job(store);sent=job(store,'AI Engineer')
    for jid in (queued,sent):store.execute('INSERT INTO company_slot VALUES(?,?,?)',(jid,'example',now()-86400))
    store.update_job(sent,status='uncertain',submission_state='pending')
    store.event('submitting','Attempt',sent)
    rid=store.enqueue('apply',queued,delay=86400)
    store.execute('UPDATE run SET error=? WHERE id=?',('Waiting between applications at this employer.',rid))
    company_policy.migrate_daily_policy(store)
    assert store.get('preferences')=={'paused':True,'daily_limit':80,'company_daily_limit':10}
    assert [r['job_id'] for r in store.rows('SELECT job_id FROM company_slot')]==[sent]
    assert store.one('SELECT available_at,error FROM run WHERE id=?',(rid,))['error'] is None
    assert store.job(sent)['submission_state']=='pending'
    company_policy.check(store,queued,reserve=True)
    company_policy.migrate_daily_policy(store)
    assert store.one('SELECT count(*) n FROM company_slot')['n']==2


def test_same_verified_role_cannot_reserve_a_second_record(store):
    a=job(store);b=job(store,'Different board label')
    for jid in (a,b):store.update_job(jid,apply_url='https://jobs.lever.co/example/abc/apply')
    assert company_policy.check(store,a,reserve=True)['allowed']
    assert not company_policy.check(store,b,reserve=True)['allowed']


def test_claim_isolated_by_job_and_lane(store):
    a=job(store);b=job(store,'AI Engineer',company='Elsewhere')
    store.enqueue('apply',a);store.enqueue('evaluate',a);store.enqueue('evaluate',b)
    assert store.claim(('apply',))['job_id']==a
    assert store.claim(('evaluate',))['job_id']==b
    assert store.claim(('evaluate',)) is None


@pytest.mark.asyncio
@pytest.mark.parametrize('status,expected',[('conflict','skipped'),('unknown','review')])
async def test_score_cannot_override_essential_gate(store,status,expected):
    store.set('profile',Profile(volume_mode=True,apply_with_missing_terms=True).model_dump())
    store.set('preferences',Preferences(min_score=60).model_dump())
    jid=job(store);store.update_job(jid,description='Production Go is required.')
    result=fit_result(score=99,eligibility=[{'requirement':'Go','posting_quote':'Production Go is required.','kind':'essential','status':status,'candidate_sources':[],'reason':'No hands-on Go experience.'}])
    await matching.evaluate(store,SimpleNamespace(decide=AsyncMock(return_value=result)),jid)
    assert store.job(jid)['status']==expected


def test_permissions_are_not_professional_experience(store):
    answers.save_clean(store,knowledge.AI_NOTICE_PERMISSION,'Yes, AI-assisted applications may proceed.')
    store.execute('INSERT INTO evidence VALUES(?,?,?,?,?,?)',('automation','experience','Built AI workflows and scoped MCP tools.','Pine page','verified',now()))
    result=knowledge.search(store,'AI automation MCP workflows')
    assert 'scoped MCP' in dump(result) and 'applications may proceed' not in dump(result)


def test_clean_active_answer_retains_history_and_retrieval_refreshes(store):
    aid=answers.save_clean(store,'Go experience?','never used go')
    answers.save_clean(store,'Go experience?',"I haven't used Go.")
    assert store.one('SELECT answer FROM answer WHERE id=?',(aid,))['answer']=="I haven't used Go."
    assert store.one('SELECT count(*) n FROM answer_revision')['n']==1
    assert "haven't" in dump(knowledge.search(store,'Golang background'))


def test_one_employment_answer_supports_different_question_wordings(store):
    aid=answers.save_clean(store,'What are your current or previous job titles?',
                           'My most recent role was Co-Founder & Software Engineer at Example Systems. Before that, I worked as a freelance Data Analyst through Example Analytics.')
    for question in ('What position did you hold at your last company?',
                     'Tell us about your previous role.', 'What is your occupation?'):
        result=knowledge.search(store,question)
        assert any(f['source'].startswith('answer:'+aid+':') for f in result['evidence'])
    assert store.one('SELECT count(*) n FROM answer')['n']==1


def test_hn_comments_preserve_full_post_and_only_import_individual_ats_roles():
    urls,leads=early_discovery.comment_jobs({'id':123,'text':'Example | Remote | Backend Engineer<p>Build APIs. <a href="https://jobs.ashbyhq.com/example">Careers</a> <a href="https://jobs.ashbyhq.com/example/aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa">Apply</a>'})
    assert len(urls)==1 and 'Build APIs' in leads[0]['text']
    assert early_discovery.comment_jobs({'id':123,'deleted':True})==([],[])


def test_form_d_excludes_amendments_and_funds():
    text='1|Example Tech|D|2026-12-01|edgar/data/1/001-22.txt\n2|Example Fund|D|2026-12-01|edgar/data/2/002-22.txt\n3|Another|D/A|2026-12-01|edgar/data/3/003-22.txt'
    rows=list(early_discovery.form_d_candidates(text));assert len(rows)==1 and rows[0]['name']=='Example Tech'


def test_workspace_message_mapping_preserves_email_body():
    from app.mail import body_text
    result=WorkspaceGmail.message({'id':'a','threadId':'t','sender':'recruiter@example.com','subject':'Interview','date':'2026-12-02T12:00:00Z','plaintextBody':'Pick a time.','labelIds':['INBOX']})
    assert body_text(result['payload'])=='Pick a time.' and int(result['internalDate'])>0


@pytest.mark.asyncio
async def test_matching_cache_invalidates_when_evidence_changes(store):
    store.set('profile',Profile(apply_with_missing_terms=True).model_dump())
    jid=job(store);ai=SimpleNamespace(decide=AsyncMock(return_value=fit_result(eligibility=[])))
    await matching.evaluate(store,ai,jid);await matching.evaluate(store,ai,jid)
    assert ai.decide.await_count==1
    answers.save_clean(store,'Relevant database experience','Built PostgreSQL pipelines.')
    await matching.evaluate(store,ai,jid);assert ai.decide.await_count==2


def test_manual_application_history_also_uses_employer_slot(store):
    a=job(store);b=job(store,'AI Engineer')
    store.update_job(a,status='applied',submission_state='manual',applied_at=now())
    assert company_policy.check(store,b)['allowed']
    assert store.one('SELECT count(*) n FROM company_slot')['n']==1
    assert store.one('SELECT created_at FROM company_slot')['created_at']>=company_policy.day_window(now())[0]


def test_privacy_permission_kept_separate_from_experience(store):
    answers.save_clean(store,knowledge.PRIVACY_PERMISSION,'Accept routine required recruiting privacy notices.')
    assert knowledge.privacy_permission(store)
    assert not knowledge.search(store,'privacy notices')['evidence']


@pytest.mark.asyncio
async def test_claimed_qualification_requires_real_sources(store):
    store.set('profile',Profile(volume_mode=True,apply_with_missing_terms=True).model_dump())
    jid=job(store);store.update_job(jid,description='Production Go is required.')
    result=fit_result(score=99,eligibility=[{'requirement':'Go','posting_quote':'Production Go is required.','kind':'essential','status':'supported','candidate_sources':['invented:1'],'reason':'Supported.'}])
    await matching.evaluate(store,SimpleNamespace(decide=AsyncMock(return_value=result)),jid)
    assert store.job(jid)['status']=='review'


def test_employer_daily_preference_replaces_legacy_controls(client):
    assert client.get('/api/state').json()['preferences']['company_daily_limit']==10
    assert client.put('/api/preferences',json={'company_daily_limit':10}).status_code==200
    for value in (0,11):assert client.put('/api/preferences',json={'company_daily_limit':value}).status_code in (400,422)
    assert client.put('/api/preferences',json={'company_monthly_limit':2}).status_code in (400,422)
    assert client.post('/api/jobs/missing/company-override',json={'reason':'Legacy exception'}).status_code==404

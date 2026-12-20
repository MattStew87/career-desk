"""SAIC is graded on its own clock and can only be submitted outside Career Desk."""
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app import company_policy, discovery, networking, saic, saic_review as review, sessions
from app.store import dump, now
from test_core import client, store
from test_daily_sessions import setup
from test_workflow import fit_result


def post(n,**changes):
    job=saic.posting(dict(Id=n,Title='Data Engineer',PrimaryLocation='Remote US',
        ExternalDescriptionStr=f'Build production data pipelines. Team {n}.',
        ExternalPostedStartDate='2026-12-10',requisitionFlexFields=[
            {'Prompt':'Minimum Clearance Required','Value':'None'},
            {'Prompt':'Clearance Level Must Be Able to Obtain','Value':'Secret'}]))
    return dict(job,**changes)


def board(s):
    setup(s)
    s.set('profile',{**s.get('profile'),'salary_min':60000,'country':'United States'})
    s.execute("""INSERT INTO source(id,kind,name,locator,enabled) VALUES
        ('official','careers','SAIC','https://jobs.saic.com/search/jobs?q=',1)""")


def grade(score):
    return fit_result(score=score,role_track='data',core_duty_quote='Build production data pipelines')


@pytest.mark.parametrize('month,day,hours',[(3,7,23),(10,31,25)])
def test_daily_wall_clock_handles_dst(month,day,hours):
    start=datetime(2026,month,day,9,tzinfo=review.TZ).timestamp()
    assert review.next_run(start-1)==start
    assert review.next_run(start)==start+hours*3600


@pytest.mark.asyncio
async def test_paused_clock_full_screen_history_cache_and_failure(client,monkeypatch):
    s=client.app.state.store
    board(s)
    prefs=s.get('preferences')
    old,_=s.upsert_job(dict(company='SAIC, Inc.',status='rejected',description='Job ID: 2612345'))
    jobs=[post(2612345),post(123),post(123),post(124),post(125,location='Toronto, Canada'),
          post(126,title='Senior Data Engineer'),post(127,salary_max=100),
          post(128,description='Build production data pipelines.\nMinimum Clearance Required: Secret')]
    read=AsyncMock(return_value=jobs)
    monkeypatch.setattr(saic,'fetch_jobs',read)
    ai=SimpleNamespace(decide=AsyncMock(side_effect=[grade(74),grade(75)]))
    await review.run_due(s,ai)
    read.assert_not_called()
    for i in range(2):
        s.set('saic_next_scan',now()-1)
        await review.run_due(s,ai)
        await review.run_due(s,ai)
        assert read.await_count==i+1
        assert ai.decide.await_count==2
        assert 'networking' not in ai.decide.await_args.args[3]['properties']
        assert not s.one('SELECT 1 FROM batch_item')
        assert not s.one('SELECT 1 FROM run')
        assert not s.one('SELECT 1 FROM research_run')
        assert not s.one('SELECT 1 FROM networking_job')
        assert s.job(old)['status']=='rejected'
        assert s.get('preferences')==prefs
    assert s.one('SELECT count(*) n FROM job')['n']==2
    rows=client.get('/api/jobs?group=saic_review&view=summary').json()
    assert len(rows)==1 and rows[0]['fit']['score']==75
    assert rows[0]['url']==post(124)['url'] and 'obtain: Secret' in rows[0]['clearance']
    jid=rows[0]['id']
    assert not client.get('/api/jobs?group=review').json()
    assert not networking.ensure(s,jid)
    for kind in ('apply','network_score','evaluate'):
        assert not s.enqueue(kind,jid)
    assert not company_policy.check(s,jid,reserve=True)['allowed']
    for action in ('approve','evaluate','resume','networking/retry','networking/release'):
        assert client.post(f'/api/jobs/{jid}/{action}').status_code==400
    success=s.get('saic_last_success')
    assert success
    read.side_effect=ValueError('Incomplete posting')
    s.set('saic_next_scan',now()-1)
    await review.run_due(s,ai)
    assert s.get('saic_last_success')==success
    status=s.one("SELECT count,last_error FROM source WHERE id='official'")
    assert status['count']==len(jobs) and 'Incomplete posting' in status['last_error']
    assert client.post(f'/api/jobs/{jid}/saic_applied').is_success
    assert client.post(f'/api/jobs/{jid}/saic_applied').status_code==400
    assert s.job(jid)['submission_state']=='pending'
    assert s.one("SELECT 1 FROM task WHERE job_id=? AND kind='submission_uncertain'",(jid,))
    assert client.post(f'/api/jobs/{jid}/reconcile',json={'outcome':'received','evidence':'Received portal receipt'}).is_success
    assert client.get(f'/api/jobs/{jid}').json()['workflow_group']=='applied'
    assert not s.one("SELECT 1 FROM run WHERE kind='apply'")


def test_failed_manual_submission_skips_saic_without_a_retry(client):
    s=client.app.state.store
    board(s)
    jid,_=s.upsert_job(post(101))
    s.update_job(jid,status='uncertain',submission_state='pending')
    assert client.post(f'/api/jobs/{jid}/skip').status_code==400
    evidence={'outcome':'not_received','evidence':'The employer explicitly rejected the submission.'}
    assert client.post(f'/api/jobs/{jid}/reconcile',json=evidence).is_success
    assert client.get(f'/api/jobs/{jid}').json()['workflow_group']=='skipped'
    assert not s.one("SELECT 1 FROM run WHERE kind='apply'")


@pytest.mark.asyncio
async def test_no_partial_publication_on_grading_failure(store,monkeypatch):
    board(store)
    monkeypatch.setattr(saic,'fetch_jobs',AsyncMock(return_value=[post(11),post(12)]))
    ai=SimpleNamespace(decide=AsyncMock(side_effect=[grade(88),RuntimeError('private error')]))
    store.set('saic_next_scan',now()-1)
    await review.run_due(store,ai)
    assert not store.one('SELECT 1 FROM job')
    assert not store.get('saic_last_success')
    assert 'grading: RuntimeError.' in store.one('SELECT last_error FROM source')['last_error']
    store.execute('UPDATE source SET enabled=0')
    store.set('saic_next_scan',now()-1)
    await review.run_due(store,ai)
    saic.fetch_jobs.assert_awaited_once()


@pytest.mark.asyncio
async def test_normal_discovery_skips_official_and_syndicated_jobs(store,monkeypatch):
    board(store)
    sessions.action(store,'start',{'id':None})
    store.set('source_expansion_at',now())
    store.execute("INSERT INTO source(id,kind,name,locator,enabled) VALUES('other','careers','Other','https://example.org',1)")
    read=AsyncMock(return_value=[post(33,company='Unknown'),post(34,company='Science Applications International Corporation',
                        url='https://example.org/34',apply_url='',external_key='other:34',source='external')])
    monkeypatch.setattr(discovery,'fetch_source',read)
    await discovery.scan(store)
    assert [c.args[0]['id'] for c in read.await_args_list]==['other']
    assert not store.one('SELECT 1 FROM job')
    assert not store.one('SELECT 1 FROM batch_item')
    assert not store.one("SELECT 1 FROM run WHERE kind='evaluate'")


@pytest.mark.parametrize('score,expected',[(74,'skipped'),(75,'saic_review'),(98,'saic_review')])
def test_legacy_referral_never_releases_to_automation(client,score,expected):
    s=client.app.state.store
    s.set('employer_referrals',{'saic':'Existing referral'})
    jid,_=s.upsert_job(dict(post(321),status='matched',fit=dump(grade(score))))
    s.execute("INSERT INTO networking_job(job_id,fingerprint,state,reason,updated_at) VALUES(?,'legacy','held','Referral',?)",(jid,now()))
    s.task('networking','Referral','Existing details',jid,details={'referral_group':'networking_saic'})
    assert client.get(f'/api/jobs/{jid}').json()['workflow_group']==expected
    with pytest.raises(ValueError):networking.release(s,jid)
    assert s.get('employer_referrals')=={'saic':'Existing referral'}
    assert not s.rows('SELECT * FROM research_run')

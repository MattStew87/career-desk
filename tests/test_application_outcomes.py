import json
from types import SimpleNamespace
from unittest.mock import AsyncMock
import pytest
from app import posting_health
from app.browser import BrowserRunner
from app.mail import Gmail
from test_core import store
from test_quick_apply import LINKEDIN,fixture_browser


@pytest.mark.parametrize('submission',['none','pending','confirmed'])
def test_observed_closure_preserves_receipts_and_closes_only_unsent_work(store,submission):
    jid,_=store.upsert_job({'title':'Backend Engineer','company':'Example','status':'needs_you','submission_state':submission})
    store.task('browser','Technical issue','Old block',jid,details={'question':''})
    store.execute("INSERT INTO networking_job(job_id,fingerprint,state,held_at,updated_at) VALUES(?,'proof','held',1,1)",(jid,))
    before=store.job(jid)
    changed=posting_health.observed_block(store,jid,'closed','Posting explicitly closed',{'url':LINKEDIN,'text':'No longer accepting applications'})
    assert changed==(submission=='none')
    after=store.job(jid)
    assert after['submission_state']==submission and after['applied_at']==before['applied_at']
    assert after['status']==('skipped' if submission=='none' else 'needs_you')
    assert store.one('SELECT state FROM task')['state']==('done' if submission=='none' else 'open')
    hold=store.one('SELECT state,held_at,released_at FROM networking_job')
    assert hold=={'state':'not_eligible' if submission=='none' else 'held','held_at':1,'released_at':None}


@pytest.mark.asyncio
async def test_live_location_metadata_is_applied_only_to_selected_role(store):
    jid,_=store.upsert_job({'title':'Backend Engineer','company':'Example','status':'applying'})
    store.set('profile',{'remote_only':True,'office_cities':['Boston','Washington, DC']})
    runner=BrowserRunner(store,SimpleNamespace(),Gmail(store))
    runner.record_screen=AsyncMock();runner.save=AsyncMock()
    posting={'url':LINKEDIN,'title':'Other role','company':'Example','location':'Seattle, WA','arrangement':'On-site'}
    assert not await runner.posting_outcome(jid,{'posting':posting})
    assert store.job(jid)['status']=='applying'
    posting['title']='Backend Engineer'
    assert await runner.posting_outcome(jid,{'posting':posting})
    job=store.job(jid)
    assert job['status']=='skipped' and job['submission_state']=='none'
    assert job['location']=='Seattle, WA · On-site'
    assert job['requirements']['observed_posting']['kind']=='location'


@pytest.mark.asyncio
async def test_site_access_is_technical_not_a_missing_personal_answer(store):
    jid,_=store.upsert_job({'status':'applying'})
    runner=BrowserRunner(store,SimpleNamespace(),Gmail(store))
    runner.record_screen=AsyncMock();runner.save=AsyncMock()
    await runner.wait_for_user(jid,'Application route needs attention','Indeed blocked access before the form loaded.')
    task=store.one('SELECT title,details FROM task')
    assert task['title']=='Application blocked by site access'
    assert json.loads(task['details'])['blocker']=='site_access'
    assert not json.loads(task['details'])['question']
    assert store.job(jid)['status']=='needs_you'


@pytest.mark.asyncio
@pytest.mark.parametrize('matching',[True,False])
async def test_offsite_apply_anchor_uses_existing_verified_same_tab_route(tmp_path,monkeypatch,matching):
    store,jid,runner,requests=await fixture_browser(tmp_path,monkeypatch,LINKEDIN)
    try:
        session=await runner.session(jid);page=session['page']
        await page.set_content('''<title>Backend Engineer | Test employer | LinkedIn</title><div class="random-header"><div><a href="https://www.linkedin.com/company/test/">Test employer</a></div><div><p>Backend Engineer</p><p>Remote US</p></div><div><a target="_blank" href="https://employer.example/job">Apply</a></div></div><aside>No longer accepting applications<a href="https://other.example/job">Apply</a></aside>''')
        observation=await runner.observe(jid)
        assert not observation['posting']['closed'] and observation['posting']['arrangement']==''
        assert len(observation['controls'])==1
        target=observation['controls'][0]['id']
        importer=AsyncMock(return_value={'title':'Backend Engineer','company':'Test employer' if matching else 'Other employer','url':'https://employer.example/job'})
        monkeypatch.setattr('app.discovery.import_url',importer)
        try:await runner.action(jid,{'action':'click','target':target,'value':''})
        except Exception:
            if matching:raise
        importer.assert_awaited_once_with('https://employer.example/job')
        assert session['scope'].external is matching
        if matching:assert page.url=='https://employer.example/job'
        assert len(session['context'].pages)==1
        assert not any(method=='POST' for method,_,_ in requests)
    finally:await runner.close()


@pytest.mark.parametrize('path',['/redir/redirect','/safety/go'])
def test_only_safe_observed_external_redirect_is_allowed(path):
    from app.quick_apply import application_scope
    from urllib.parse import urlencode
    scope=application_scope(LINKEDIN);scope.active=True
    def request(target):return scope.request('https://www.linkedin.com'+path+'?'+urlencode({'url':target}),'GET','document')
    assert request('https://employer.example/job/123')
    assert not request('https://www.linkedin.com/messaging/')
    assert not request('javascript:alert(1)')
    assert not request('https://user:password@employer.example/job')
    assert not scope.request('https://www.linkedin.com'+path+'?url=https://employer.example/job','POST','document')


@pytest.mark.asyncio
async def test_recommendation_apply_cannot_supply_missing_selected_job_control(tmp_path,monkeypatch):
    store,jid,runner,requests=await fixture_browser(tmp_path,monkeypatch,LINKEDIN)
    try:
        session=await runner.session(jid)
        await session['page'].set_content('<title>Backend Engineer | Test employer | LinkedIn</title><div><p>Test employer</p><p>Backend Engineer</p><p>Remote US</p></div><aside><a href="https://other.example/job">Apply</a></aside>')
        observation=await runner.observe(jid)
        assert observation['posting'] is None and not observation['controls']
        assert not any(method=='POST' for method,_,_ in requests)
    finally:await runner.close()

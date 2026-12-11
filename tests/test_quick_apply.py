import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from app.quick_apply import application_scope, scoped_state
from app.research_access import allowed_request, application_destination
from app.browser import BrowserRunner
from app.mail import Gmail
from test_application import prepared_store, Planner

LINKEDIN='https://www.linkedin.com/jobs/view/123456'
INDEED='https://www.indeed.com/viewjob?jk=ab5235b5ec0e74c5'

@pytest.mark.parametrize('url',[LINKEDIN,INDEED])
def test_research_does_not_gain_application_permissions(url):
    with pytest.raises(ValueError): application_destination(url)
    assert not allowed_request(url,'POST')
    scope=application_scope(url)
    assert scope.native_url(url)
    assert not scope.native_url(url.replace('123456','999999').replace('ab5235b5ec0e74c5','1111111111111111'))


def test_account_state_is_scoped():
    state={'cookies':[{'domain':'.linkedin.com','value':'a'},{'domain':'.indeed.com','value':'b'},{'domain':'evilindeed.com','value':'c'}], 'origins':[{'origin':'https://www.indeed.com'},{'origin':'https://www.linkedin.com'}]}
    assert scoped_state(state,'indeed')=={'cookies':[state['cookies'][1]],'origins':[state['origins'][0]]}

@pytest.mark.parametrize('site,endpoint',[(LINKEDIN,'https://www.linkedin.com/voyager/api/jobs/jobApplications'),(INDEED,'https://smartapply.indeed.com/beta/indeedapply/form/submit')])
def test_submission_requires_active_form_and_reserved_submit_action(site,endpoint):
    scope=application_scope(site)
    assert not scope.request(endpoint,'POST','xhr')
    scope.active=True;scope.action='click'
    assert not scope.request(endpoint,'POST','xhr')
    scope.action='submit';scope.submitting=True
    assert scope.request(endpoint,'POST','xhr')
    assert not scope.request(endpoint,'POST','xhr','{"jobId":"different-role"}')
    assert not scope.request(endpoint,'POST','xhr','{"followCompany":true}')
    assert not scope.request(endpoint,'POST','xhr','{"jobPosting":"urn:li:fsd_jobPosting:999"}')
    scope.action=None
    assert not scope.request(endpoint,'POST','xhr')

@pytest.mark.parametrize('url',[
 'https://www.linkedin.com/voyager/api/messaging/conversations',
 'https://www.linkedin.com/voyager/api/voyagerRelationshipsDashMemberRelationships?action=follow',
 'https://www.linkedin.com/voyager/api/jobs/jobApplications?action=withdraw',
 'https://www.linkedin.com/voyager/api/graphql?action=submitApplication',
 'https://www.indeed.com/profile',
 'https://smartapply.indeed.com/beta/indeedapply/api/updateProfile',
 'https://smartapply.indeed.com/beta/indeedapply/form/unknown',
 'https://evil.example/submit',
])
def test_unrelated_or_unknown_writes_fail_closed(url):
    for source in (LINKEDIN,INDEED):
        scope=application_scope(source);scope.active=True;scope.action='submit';scope.submitting=True
        assert not scope.request(url,'POST','xhr')


class NativePlanner(Planner):
    async def decide(self,purpose,instructions,payload,schema,*args,**kwargs):
        controls=payload['page']['controls']
        assert not any(c['label']=='Message recruiter' for c in controls)
        launch=next((c for c in controls if c['label'].strip() in ('Easy Apply','Apply now')),None)
        if launch:return {'action':'click','target':launch['id'],'value':'','reason':'Open this job application','question':'','fact_sources':[],'x':0,'y':0}
        result=await super().decide(purpose,instructions,payload,schema,*args,**kwargs)
        if result['action']=='submit':result['target']=next(c['id'] for c in controls if c['label']=='Submit application')
        return result


async def fixture_browser(tmp_path,monkeypatch,source,*,confirm=True,external=False):
    store,jid,document=prepared_store(tmp_path,source)
    # Existing test settings skip networking; production keeps its normal hold gate.
    store.update_job(jid,document_id=document['id'])
    browser=BrowserRunner(store,NativePlanner(),Gmail(store))
    monkeypatch.setattr('app.research_access.ResearchClient.call',AsyncMock(return_value={'cookies':[],'origins':[]}))
    monkeypatch.setattr('app.browser.public_url',AsyncMock())
    await browser.start()
    original=browser.browser.new_context
    requests=[]
    async def new_context(**kwargs):
        context=await original(**kwargs)
        async def site(route):
            req=route.request;requests.append((req.method,req.url,req.post_data or ''))
            if req.method=='POST':
                body='<div class="jobs-easy-apply-modal">Your application has been submitted.</div>' if confirm else '<main>Something went wrong. Check your email.</main>'
                return await route.fulfill(status=200,content_type='text/html',body=body)
            if '/beta/indeedapply/' in req.url or 'employer.example' in req.url:
                return await route.fulfill(status=200,content_type='text/html',body=form('https://smartapply.indeed.com/beta/indeedapply/form/submit' if not external else 'https://employer.example/submit'))
            native_form=form('https://www.linkedin.com/voyager/api/jobs/jobApplications').replace('<form ', '''<form onsubmit="event.preventDefault();fetch(this.action,{method:'POST',body:new FormData(this)}).then(r=>r.text()).then(html=>document.body.innerHTML=html)" ''')
            if source==LINKEDIN:
                page='<h1>Backend Engineer</h1><p>Test employer</p><button>Message recruiter</button><button class="jobs-apply-button" onclick="this.remove();document.getElementById(\'apply\').hidden=false">Easy Apply</button><div id="apply" hidden>'+native_form+'</div>'
            else:
                target='https://employer.example/job' if external else 'https://smartapply.indeed.com/beta/indeedapply/form/contact-info'
                page='<h1>Backend Engineer</h1><p>Test employer</p><button>Message recruiter</button><a class="indeed-apply-button" href="'+target+'">Apply now</a>'
            return await route.fulfill(status=200,content_type='text/html',body=page)
        await context.route('**/*',site)
        return context
    monkeypatch.setattr(browser.browser,'new_context',new_context)
    return store,jid,browser,requests


def form(endpoint):
    return '''<main class="jobs-easy-apply-modal"><form method="post" action="'''+endpoint+'''" enctype="multipart/form-data">
    <label>First name<input name="first" required></label><label>Last name<input name="last" required></label><label>Email<input name="email" required></label>
    <label>Resume<input name="resume" type="file" required></label><label><input name="followCompany" type="checkbox" checked>Follow company</label>
    <button type="submit">Submit application</button></form></main>'''

@pytest.mark.asyncio
@pytest.mark.parametrize('source',[LINKEDIN,INDEED])
async def test_native_application_same_pipeline_receipt_answers_and_no_follow(tmp_path,monkeypatch,source):
    store,jid,browser,requests=await fixture_browser(tmp_path,monkeypatch,source)
    try:
        await browser.run(jid)
        job=store.job(jid)
        assert job['status']=='applied' and job['submission_state']=='confirmed'
        posts=[r for r in requests if r[0]=='POST']
        assert len(posts)==1
        assert 'followCompany' not in posts[0][2]
        assert 'candidate@example.com' in posts[0][2]
        event=json.loads(store.one("SELECT details FROM event WHERE kind='submitted'")['details'])
        assert event['application_method']=='quick_apply' and event['answers'] and event['document_id']
        with pytest.raises(ValueError,match='previous submission'):await browser.run(jid)
        assert len([r for r in requests if r[0]=='POST'])==1
    finally:await browser.close()

@pytest.mark.asyncio
async def test_board_actions_cannot_message_or_use_coordinates(tmp_path,monkeypatch):
    store,jid,browser,requests=await fixture_browser(tmp_path,monkeypatch,LINKEDIN)
    try:
        session=await browser.session(jid)
        observed=await browser.observe(jid)
        assert [c['label'] for c in observed['controls']]==['Easy Apply']
        with pytest.raises(ValueError,match='observed application control'):
            await browser.action(jid,{'action':'click_xy','x':1,'y':1})
        with pytest.raises(ValueError,match='observed application control'):
            await browser.action(jid,{'action':'navigate','value':'https://www.linkedin.com/messaging/'})
        response=await session['page'].evaluate("async()=>{try{await fetch('/voyager/api/messaging/conversations',{method:'POST',body:'test'});return true}catch{return false}}")
        assert response is False and not any(r[0]=='POST' for r in requests)
    finally:await browser.close()

@pytest.mark.asyncio
async def test_uncertain_native_submission_is_not_retried(tmp_path,monkeypatch):
    store,jid,browser,requests=await fixture_browser(tmp_path,monkeypatch,INDEED,confirm=False)
    try:
        await browser.run(jid)
        assert store.job(jid)['submission_state']=='pending'
        assert store.job(jid)['status']=='uncertain'
        with pytest.raises(ValueError,match='previous submission'):await browser.run(jid)
        assert len([r for r in requests if r[0]=='POST'])==1
    finally:await browser.close()

@pytest.mark.asyncio
async def test_verified_external_apply_link_uses_normal_runner(tmp_path,monkeypatch):
    store,jid,browser,requests=await fixture_browser(tmp_path,monkeypatch,INDEED,external=True)
    monkeypatch.setattr('app.discovery.import_url',AsyncMock(return_value={'company':'Test employer','title':'Backend Engineer','url':'https://employer.example/job','apply_url':'https://employer.example/job'}))
    try:
        await browser.run(jid)
        assert store.job(jid)['status']=='applied'
        assert len([r for r in requests if r[0]=='POST'])==1
        event=json.loads(store.one("SELECT details FROM event WHERE kind='submitted'")['details'])
        assert event['application_method']=='employer_site'
    finally:await browser.close()

@pytest.mark.asyncio
async def test_pause_and_referral_hold_still_block_quick_apply(tmp_path,monkeypatch):
    store,jid,browser,requests=await fixture_browser(tmp_path,monkeypatch,LINKEDIN)
    try:
        prefs=store.get('preferences');prefs['paused']=True;store.set('preferences',prefs)
        with pytest.raises(ValueError,match='Worker is paused'):await browser.run(jid)
        prefs['paused']=False;store.set('preferences',prefs)
        monkeypatch.setattr('app.networking.ensure',lambda *_:False)
        with pytest.raises(ValueError,match='referral hold'):await browser.run(jid)
        assert not requests
    finally:await browser.close()

@pytest.mark.asyncio
async def test_mismatched_employer_redirect_cannot_submit(tmp_path,monkeypatch):
    store,jid,browser,requests=await fixture_browser(tmp_path,monkeypatch,INDEED,external=True)
    monkeypatch.setattr('app.discovery.import_url',AsyncMock(return_value={'company':'Different employer','title':'Backend Engineer','url':'https://employer.example/job'}))
    try:
        with pytest.raises(Exception):await browser.run(jid)
        assert not any(r[0]=='POST' or 'employer.example' in r[1] for r in requests)
        assert store.job(jid)['submission_state']=='none'
    finally:await browser.close()

@pytest.mark.asyncio
async def test_posting_text_is_not_a_submission_receipt(tmp_path,monkeypatch):
    store,jid,browser,requests=await fixture_browser(tmp_path,monkeypatch,INDEED)
    try:
        session=await browser.session(jid)
        session['scope'].active=True;session['scope'].launched=True
        store.update_job(jid,submission_state='pending')
        await session['page'].set_content('<h1>Backend Engineer</h1><p>Job description: Thank you for applying.</p>')
        assert await browser.confirmed(jid) is False
        assert store.job(jid)['submission_state']=='pending'
    finally:await browser.close()

from unittest.mock import AsyncMock

import pytest

from app.browser import BrowserRunner
from app.browser_view import BrowserView, challenge_url
from app.mail import Gmail
from app.providers import TemporaryProviderError
from app.store import now
from test_core import client, store
from test_application import application_site, prepared_store, submit_without_receipt


def test_missing_page_never_reopens_or_queues_application(client):
    store=client.app.state.store
    jid,_=store.upsert_job({'title':'Engineer','company':'Fixture','status':'uncertain'})
    store.update_job(jid,submission_state='pending')
    client.app.state.browser.session=AsyncMock(side_effect=AssertionError('Must not reopen'))
    for action in ('open','finish'):
        response=client.post('/api/jobs/'+jid+'/browser/'+action,json={})
        assert response.status_code==200 and not response.json()['available']
        assert 'No page has been reopened' in response.json()['message']
    assert store.job(jid)['submission_state']=='pending'
    assert not store.one('SELECT * FROM run WHERE job_id=?',(jid,))
    client.app.state.browser.session.assert_not_called()


@pytest.mark.parametrize('state,question,expected_run',[
    ('none','','apply'),('none','Which start date should I use?',None),('pending','','mail'),
])
def test_finishing_view_respects_questions_and_uncertain_submissions(client,monkeypatch,state,question,expected_run):
    store=client.app.state.store
    jid,_=store.upsert_job({'title':'Engineer','company':'Fixture','status':'uncertain' if state=='pending' else 'needs_you'})
    store.update_job(jid,submission_state=state)
    tid=store.task('browser','Needs attention','',jid,details={'question':question})
    monkeypatch.setattr(BrowserView,'handle',AsyncMock(return_value={'released':True,'confirmed':False}))
    response=client.post('/api/jobs/'+jid+'/browser/finish',json={'lease':'fixture'})
    assert response.status_code==200,response.text
    runs=store.rows('SELECT kind FROM run')
    assert [r['kind'] for r in runs]==([expected_run] if expected_run else [])
    assert store.job(jid)['submission_state']==state
    if question: assert store.one('SELECT state FROM task WHERE id=?',(tid,))['state']=='open'


@pytest.mark.parametrize('url,allowed',[
    ('https://www.google.com/recaptcha/api2/bframe',True),
    ('https://newassets.hcaptcha.com/captcha/frame',True),
    ('https://challenges.cloudflare.com/turnstile/v0',True),
    ('https://www.google.com/search',False),
    ('https://hcaptcha.com.attacker.test/captcha',False),
    ('https://jobs.example.test/submit',False),
])
def test_only_recognized_challenge_frames(url,allowed):
    assert challenge_url(url)==allowed


@pytest.mark.asyncio
async def test_human_view_shares_page_blocks_submit_and_serializes_access(store,application_site):
    url,handler=application_site
    jid,_=store.upsert_job({'title':'Engineer','company':'Fixture','url':url,'status':'needs_you'})
    browser=BrowserRunner(store,None,Gmail(store),allow_local=True);view=BrowserView(browser)
    try:
        session=await browser.session(jid);page=session['page']
        screen=await view.handle(jid,'open',{})
        assert screen['available'] and screen['image'].startswith('data:image/jpeg;base64,')
        assert view.status(jid)['held']
        with pytest.raises(TemporaryProviderError,match='manual verification'): await browser.run(jid)
        with pytest.raises(ValueError,match='another dashboard'): await view.handle(jid,'open',{})
        button=await page.get_by_role('button',name='Submit application').bounding_box()
        with pytest.raises(ValueError,match='Only CAPTCHA controls'):
            await view.handle(jid,'click',{**screen,'x':button['x']+5,'y':button['y']+5})
        assert not handler.submissions
        await page.route('https://www.google.com/recaptcha/**',lambda route:route.fulfill(content_type='text/html',body='<button style="width:100px;height:60px" onclick="this.textContent=\'Verified\'">Verify</button>'))
        await page.evaluate('''()=>{const f=document.createElement('iframe');f.src='https://www.google.com/recaptcha/api2/anchor';f.id='challenge';f.style='display:block;width:320px;height:150px';document.body.append(f)}''')
        button=page.frame_locator('#challenge').get_by_role('button',name='Verify',exact=True)
        await button.wait_for()
        screen=await view.handle(jid,'refresh',screen)
        box=await button.bounding_box()
        next_screen=await view.handle(jid,'click',{**screen,'x':box['x']+20,'y':box['y']+20})
        assert await page.frame_locator('#challenge').get_by_role('button',name='Verified',exact=True).count()==1
        assert not handler.submissions
        with pytest.raises(ValueError,match='out of date'):
            await view.handle(jid,'click',{**screen,'x':box['x']+20,'y':box['y']+20})
        store.update_job(jid,status='skipped')
        with pytest.raises(ValueError,match='inspection only'):
            await view.handle(jid,'click',{**next_screen,'x':box['x']+20,'y':box['y']+20})
        await view.handle(jid,'release',next_screen)
        assert not browser.manual_active(jid)
        session['busy']=True
        with pytest.raises(ValueError,match='agent is using'): await view.handle(jid,'open',{})
        session['busy']=False
        screen=await view.handle(jid,'open',{})
        session['viewer']['until']=now()-1
        assert not browser.manual_active(jid)
        with pytest.raises(ValueError,match='expired'): await view.handle(jid,'refresh',screen)
        await page.close()
        assert not (await view.handle(jid,'open',{}))['available']
    finally: await browser.close()


@pytest.mark.asyncio
@pytest.mark.parametrize('delivered',[False,True])
async def test_finish_reads_receipt_without_new_submission(tmp_path,application_site,monkeypatch,delivered):
    url,handler=application_site
    store,jid,doc=prepared_store(tmp_path,url)
    store.update_job(jid,document_id=doc['id'])
    browser=BrowserRunner(store,None,Gmail(store),allow_local=True);view=BrowserView(browser)
    try:
        session=await browser.session(jid)
        if delivered:await submit_without_receipt(browser,jid,handler,monkeypatch)
        else:store.update_job(jid,status='uncertain',submission_state='pending')
        screen=await view.handle(jid,'open',{})
        assert not (await view.handle(jid,'finish',screen))['confirmed']
        assert store.job(jid)['submission_state']=='pending'
        assert len(handler.submissions)==int(delivered)
        await session['page'].set_content('<h1>Your application has been received.</h1>')
        screen=await view.handle(jid,'open',{})
        result=await view.handle(jid,'finish',screen)
        assert result['confirmed']==delivered and result['released']
        assert store.job(jid)['submission_state']==('confirmed' if delivered else 'pending')
        assert not browser.manual_active(jid) and len(handler.submissions)==int(delivered)
    finally: await browser.close()


@pytest.mark.asyncio
async def test_viewed_pages_survive_eviction_and_capacity_is_bounded(store,application_site):
    url,_=application_site
    browser=BrowserRunner(store,None,Gmail(store),allow_local=True);view=BrowserView(browser)
    jobs=[store.upsert_job({'title':'Engineer '+str(i),'company':'Fixture','url':url+'?job='+str(i)})[0] for i in range(5)]
    try:
        for jid in jobs[:3]: await browser.session(jid)
        held=await view.handle(jobs[0],'open',{})
        await browser.session(jobs[3])
        assert jobs[0] in browser.sessions and jobs[1] not in browser.sessions
        for jid in jobs[2:4]: await view.handle(jid,'open',{})
        with pytest.raises(ValueError,match='All retained browser pages'):
            await browser.session(jobs[4])
        assert len(browser.sessions)==3
        await view.handle(jobs[0],'release',held)
        await browser.session(jobs[4])
        assert jobs[0] not in browser.sessions and len(browser.sessions)==3
    finally: await browser.close()


@pytest.mark.asyncio
async def test_sms_only_on_retained_lumen_verification_page(store,application_site):
    url,handler=application_site
    jid,_=store.upsert_job({'title':'Engineer','company':'Lumen Technologies','url':url,'status':'needs_you'})
    store.set('profile',{'phone':'2025550101'})
    runner=BrowserRunner(store,None,Gmail(store),allow_local=True)
    view=BrowserView(runner)
    try:
        page=(await runner.session(jid))['page']
        markup='<div role="dialog"><h2>Check your SMS</h2>We just sent an SMS to +* ***-***-0101. Enter one-time code'+6*'<input maxlength="1">'+'<button type="button" onclick="this.parentElement.remove()">Verify</button></div>'
        await page.set_content(markup)
        assert not (await view.handle(jid,'open',{})).get('sms')
        await page.route('https://careers.lumen.com/**',lambda route:route.fulfill(content_type='text/html',body=markup))
        await page.goto('https://careers.lumen.com/careers/apply')
        lease=runner.sessions[jid]['viewer']['token']
        screen=await view.handle(jid,'refresh',{'lease':lease})
        assert screen['sms']
        with pytest.raises(ValueError):
            await view.handle(jid,'sms',{**screen,'revision':'old','code':'123456'})
        with pytest.raises(ValueError):
            await view.handle(jid,'sms',{**screen,'code':'12345'})
        assert await page.locator('input').first.input_value()==''
        result=await view.handle(jid,'sms',{**screen,'code':'123456'})
        assert result['released'] and not view.status(jid)['held'] and not await page.locator('input').count()
        assert not handler.submissions
        assert store.job(jid)['submission_state']=='none'
    finally:
        await runner.close()

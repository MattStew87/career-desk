from types import SimpleNamespace
from unittest.mock import AsyncMock
import pytest
from test_core import store
from app import captcha,recovery

@pytest.mark.asyncio
async def test_missing_widget_must_stay_absent_before_completion(store,monkeypatch):
    jid,_=store.upsert_job({'company':'Example'})
    store.set('preferences',{'paused':False})
    page=object()
    browser=SimpleNamespace(store=store,sessions={jid:{'page':page}})
    widget=AsyncMock(side_effect=[(None,None,'unknown'),None,(None,None,'unknown'),None,None,None])
    monkeypatch.setattr(captcha,'visible_widget',widget)
    monkeypatch.setattr(captcha.asyncio,'sleep',AsyncMock())
    assert await captcha.solve(browser,jid)=='solved'
    assert widget.await_count==6

@pytest.mark.asyncio
async def test_unreadable_challenge_never_claims_completion(store,monkeypatch):
    jid,_=store.upsert_job({'company':'Example'})
    store.set('preferences',{'paused':False})
    browser=SimpleNamespace(store=store,sessions={jid:{'page':object()}})
    monkeypatch.setattr(captcha,'visible_widget',AsyncMock(return_value=(None,None,'unknown')))
    monkeypatch.setattr(captcha.asyncio,'sleep',AsyncMock())
    assert await captcha.solve(browser,jid)=='blocked'

@pytest.mark.asyncio
async def test_explicit_denial_stops_without_model_or_click(store,monkeypatch):
    jid,_=store.upsert_job({'company':'Example'})
    store.set('preferences',{'paused':False})
    browser=SimpleNamespace(store=store,sessions={jid:{'page':object()}})
    monkeypatch.setattr(captcha,'visible_widget',AsyncMock(return_value=(None,None,'denied')))
    assert await captcha.solve(browser,jid)=='denied'

@pytest.mark.asyncio
async def test_frame_read_error_is_unknown():
    frame=SimpleNamespace(url='https://www.google.com/recaptcha/api2/bframe',frame_element=AsyncMock(side_effect=RuntimeError('Loading')))
    assert await captcha.visible_widget(SimpleNamespace(frames=[frame],main_frame=object()))==(None,None,'unknown')

@pytest.mark.parametrize('submission',['none','pending'])
def test_retained_verification_is_not_automatically_restarted(store,submission):
    jid,_=store.upsert_job({'company':'Example','status':'needs_you','submission_state':submission})
    store.task('browser','Complete site verification','Use the retained screen',jid,details={'intervention':'verification','question':''})
    assert recovery.restart_reason(store,jid) is None
    assert not recovery.schedule_restart(store,jid,'Retry')
    assert store.one('SELECT state FROM task')['state']=='open'
    assert not store.rows('SELECT * FROM run')
    assert store.job(jid)['submission_state']==submission

@pytest.mark.asyncio
@pytest.mark.parametrize('instruction',['Select all first squares','Please click each image containing first squares'])
async def test_browser_dynamic_tiles_are_reobserved_before_verifying(store,instruction):
    from playwright.async_api import async_playwright
    jid,_=store.upsert_job({'company':'Example'})
    store.set('preferences',{'paused':False})
    async with async_playwright() as pw:
        chrome=await pw.chromium.launch(executable_path='/usr/bin/google-chrome',headless=True)
        try:
            page=await chrome.new_page()
            await page.route('https://www.google.com/recaptcha/api2/bframe',lambda route:route.fulfill(content_type='text/html',body='''<body style="margin:0"><p id="instruction">Select all first squares</p><button style="position:absolute;left:20px;top:60px;width:100px;height:50px" onclick="document.querySelector('#instruction').textContent=++window.round===1?'Select all replacement squares':'Click Verify to finish'">Tile</button><button style="position:absolute;left:20px;top:140px;width:100px;height:50px" onclick="if(window.round===2)document.body.innerHTML='<span role=checkbox aria-checked=true>Verified</span>'">Verify</button><script>window.round=0</script></body>'''))
            await page.set_content('<iframe src="https://www.google.com/recaptcha/api2/bframe" style="width:400px;height:300px"></iframe>')
            await page.frames[1].locator('#instruction').wait_for()
            await page.frames[1].locator('#instruction').evaluate('(el,text)=>el.textContent=text',instruction)
            instructions=[]
            async def decide(purpose,prompt,context,schema,jid,**kwargs):
                assert kwargs['image']
                instructions.append(context['instruction'])
                return {'action':'click','points':[{'x':70,'y':165 if len(instructions)==3 else 85}],'reason':'Observed fixture control'}
            browser=SimpleNamespace(store=store,sessions={jid:{'page':page}},ai=SimpleNamespace(decide=decide))
            assert await captcha.solve(browser,jid)=='solved'
            assert len(instructions)==3
            assert 'first squares' in instructions[0]
            assert 'replacement squares' in instructions[1]
            assert 'Click Verify' in instructions[2]
        finally:await chrome.close()

@pytest.mark.asyncio
async def test_passive_attribution_does_not_hide_verification():
    from playwright.async_api import async_playwright
    async with async_playwright() as pw:
        browser=await pw.chromium.launch(executable_path='/usr/bin/google-chrome')
        try:
            page=await browser.new_page()
            await page.route('https://www.google.com/recaptcha/**',lambda route:route.fulfill(
                content_type='text/html',body='protected by reCAPTCHA' if route.request.url.endswith('/anchor') else 'Verify you are human'))
            await page.set_content('<div class="grecaptcha-badge"><iframe height="60" src="https://www.google.com/recaptcha/api2/anchor"></iframe></div>')
            assert await captcha.visible_widget(page) is None
            await page.set_content('<div class="grecaptcha-badge"><iframe height="60" src="https://www.google.com/recaptcha/api2/anchor"></iframe></div><iframe src="https://www.google.com/recaptcha/api2/bframe"></iframe>')
            assert (await captcha.visible_widget(page))[2]=='Verify you are human'
        finally:await browser.close()

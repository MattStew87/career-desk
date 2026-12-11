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

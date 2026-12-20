import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app import browser
from app.discovery import PostingReviewRequired
from test_core import store
from test_application import application_site


@pytest.mark.asyncio
async def test_retained_aggregator_cannot_supply_controls_or_receive_actions(store):
    page = SimpleNamespace(url='https://www.builtin.com/job/example', is_closed=lambda: False, frames=[])
    runner = browser.BrowserRunner(store, None, None)
    runner.session = AsyncMock(return_value={'page': page})
    runner._action = AsyncMock()
    with pytest.raises(PostingReviewRequired, match='Built In'):
        await runner.observe('job')
    for kind in ('fill', 'click', 'submit'):
        with pytest.raises(PostingReviewRequired, match='Built In'):
            await runner.action('job', {'action': kind})
    runner._action.assert_not_called()


@pytest.mark.asyncio
async def test_stale_iframe_target_after_reroute_cannot_be_filled(store):
    child = SimpleNamespace(url='https://jobs.builtin.com/job/example')
    page = SimpleNamespace(url='https://example.com/apply', frames=[None, child])
    runner = browser.BrowserRunner(store, None, None)
    with pytest.raises(PostingReviewRequired, match='Built In'):
        runner.target({'page':page}, '1:c1')


@pytest.mark.asyncio
async def test_child_frames_share_a_time_limit_and_keep_main_validation(store, monkeypatch):
    monkeypatch.setattr(browser, 'CHILD_FRAME_SECONDS', .05)
    main = SimpleNamespace(evaluate=AsyncMock(side_effect=[{'text':'Apply','controls':[]}, ['Missing field']]))
    async def stall():
        await asyncio.Event().wait()
    children = [SimpleNamespace(frame_element=AsyncMock(side_effect=stall)) for _ in range(25)]
    page = SimpleNamespace(url='https://example.com/apply', is_closed=lambda: False,
                           main_frame=main, frames=[main, *children])
    runner = browser.BrowserRunner(store, None, None)
    runner.session = AsyncMock(return_value={'page':page})
    result = await asyncio.wait_for(runner.observe('job'), .5)
    assert result['text'] == 'Apply' and result['validation_errors'] == ['Missing field']
    children[-1].frame_element.assert_not_called()


@pytest.mark.asyncio
async def test_rate_limited_navigation_cannot_become_an_application(store, application_site, monkeypatch):
    url, handler = application_site
    def limited(self):
        self.send_response(429)
        self.send_header('Content-Type', 'text/html')
        self.end_headers()
        self.wfile.write(b'<form><input name="email"><button>Submit</button></form>')
    monkeypatch.setattr(handler, 'do_GET', limited)
    jid, _ = store.upsert_job({'title':'Data Engineer', 'company':'Example', 'url':url})
    runner = browser.BrowserRunner(store, None, None, allow_local=True)
    try:
        with pytest.raises(PostingReviewRequired, match='rate limit'):
            await runner.session(jid)
        assert jid not in runner.sessions
        assert not store.one('SELECT 1 FROM browser_session WHERE job_id=?',(jid,))
        assert not handler.submissions
    finally:
        await runner.close()

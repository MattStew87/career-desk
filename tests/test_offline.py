"""The browser and the process must independently refuse external traffic."""
import os
from pathlib import Path
import socket
import subprocess
import sys

import pytest

from tools.isolated import require_isolation


def test_direct_replay_cannot_run(monkeypatch):
    monkeypatch.delenv('CAREER_PARENT_NETWORK', raising=False)
    with pytest.raises(RuntimeError, match='tools.isolated'):
        require_isolation()


def offline():
    if not os.environ.get('CAREER_PARENT_NETWORK'):
        pytest.skip('Run through tools.isolated to exercise the network boundary')
    require_isolation()


def test_child_sees_only_the_disposable_workspace():
    offline()
    assert not Path('/desk/data').exists()
    assert not Path('/desk/.git').exists()
    assert not any(key.lower().endswith(('_token', '_key', '_proxy')) for key in os.environ)
    assert socket.if_nameindex() == [(1, 'lo')]
    subprocess.run([sys.executable, '-c',
                    'from tools.isolated import require_isolation; require_isolation()'], check=True)


@pytest.mark.asyncio
async def test_browser_blocks_wrong_origin_method_path_and_redirect():
    offline()
    from playwright.async_api import async_playwright, Error
    from tools.replay.site import MockSite, ORIGIN

    seen = []
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(executable_path='/usr/bin/google-chrome')
        try:
            context = await browser.new_context(service_workers='block')
            site = MockSite()
            async def form(route):
                seen.append(route.request.url)
                await route.fulfill(content_type='text/html', body='<p>Local fixture</p>')
            site.on('GET', '/apply', form)
            with pytest.raises(ValueError):
                site.on('POST', '//other.example.test', form)
            await site.attach(context)
            page = await context.new_page()
            await page.goto(ORIGIN + '/apply')
            assert await page.inner_text('body') == 'Local fixture'
            for url in ('https://elsewhere.example.test/', ORIGIN + '/unregistered',
                        ORIGIN + '/apply?bad=1', 'http://127.0.0.1:8765/'):
                tab = await context.new_page()
                with pytest.raises(Error, match='ERR_BLOCKED_BY_CLIENT'):
                    await tab.goto(url, timeout=3000)
                await tab.close()
            failed = await page.evaluate("""async () => {
                try { await fetch('/apply', {method:'POST'}); return false }
                catch { return true }
            }""")
            assert failed and len(seen) == 1 and len(site.blocked) == 5
            async with page.expect_event('requestfailed', timeout=3000):
                await page.evaluate("location.assign('https://elsewhere.example.test/redirect')")
            assert site.blocked[-1] == ('GET', 'https://elsewhere.example.test/redirect')
            page = await context.new_page()
            await page.goto(ORIGIN + '/apply')
            closed = await page.evaluate("""() => new Promise(resolve => {
                const socket = new WebSocket('wss://other.example.test/socket')
                socket.onopen = () => resolve(false)
                socket.onclose = () => resolve(true)
                setTimeout(() => resolve(false), 3000)
            })""")
            assert closed and site.blocked[-1] == ('WS', 'wss://other.example.test/socket')
        finally:
            await browser.close()

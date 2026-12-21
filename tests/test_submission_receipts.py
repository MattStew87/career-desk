import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app import browser, captcha, recovery
from app.mail import Gmail
from test_application import application_site, prepared_store
from test_core import store


@pytest.mark.parametrize("provider,host", [('ashby','jobs.ashbyhq.com'), ('lever','jobs.lever.co')])
def test_confirmation_belongs_to_the_expected_opening(provider, host):
    original = 'abcdefab-1111-4444-9999-111111111111'
    url = f'https://{host}/fixture/{original}/application'
    job = dict(external_key=provider+':'+original, title='Engineer', apply_url=url)
    assert not recovery.receipt_conflict(job, url, 'Thanks for applying!', {})
    assert recovery.receipt_conflict(job, url.replace('abcdefab', 'bbbbbbbb'), 'Thanks for applying!', {})
    assert recovery.receipt_conflict(job, url.replace('/fixture/', '/another/'), 'Thanks for applying!', {})


@pytest.mark.asyncio
@pytest.mark.parametrize('before,after,status,expected', [
    ('', 'Your application has been received.', 502, 'uncertain'),
    ('', 'We received your application.', 'disconnect', 'uncertain'),
    ('', 'Thanks for applying!', 'metrics-only', 'uncertain'),
    ('', 'Sample confirmation: We received your application.', 200, 'uncertain'),
    ('', 'Example of a successful response:<p>Thanks for applying!</p>', 200, 'uncertain'),
    ('', 'Application submitted?<br>Check your inbox for an update.', 200, 'uncertain'),
    ('', 'We received your application. This is a preview of the confirmation.', None, 'uncertain'),
    ('', 'Application submitted is an example of a successful status.', 200, 'uncertain'),
    ('', 'Thank you for applying! <p>Please finish the form below.</p>', None, 'uncertain'),
    ('', 'Thank you for applying! <p>Please finish the form below.</p>', 200, 'uncertain'),
    ('', 'Application submitted. <input aria-invalid="true">', 200, 'uncertain'),
    ('', 'Thanks for applying! We could not process your application.', 200, 'uncertain'),
    ('', 'Thanks for applying. An error occurred while submitting.', 200, 'uncertain'),
    ('', 'Thanks for applying to Example Systems.', 200, 'confirmed'),
    ('', 'Application submitted. <span role="alert">Server error</span>', 200, 'uncertain'),
    ('Application submitted', 'Application submitted <p>Help</p>', 200, 'uncertain'),
    ('Application submitted', 'Application submitted <p>Fix required fields</p>', None, 'validation'),
    ('', 'Thanks for applying!', 200, 'confirmed'),
], ids=['failed-post', 'disconnect', 'metrics-only', 'example', 'sample', 'question', 'preview', 'postfix', 'incomplete',
        'intermediate', 'invalid', 'contradiction', 'inline-error', 'name', 'alert', 'unchanged', 'unsent', 'receipt'])
async def test_submit_requires_fresh_uncontradicted_receipt(
    tmp_path, application_site, monkeypatch, before, after, status, expected
):
    url, _ = application_site
    db, jid, doc = prepared_store(tmp_path, url)
    db.update_job(jid, document_id=doc['id'])
    runner = browser.BrowserRunner(db, None, Gmail(db), allow_local=True)
    monkeypatch.setattr(browser, 'asyncio', SimpleNamespace(**{**vars(asyncio), 'sleep': lambda _: asyncio.sleep(.05)}))
    monkeypatch.setattr(captcha, 'solve', AsyncMock(return_value='blocked'))
    posts = []

    async def respond(route):
        posts.append(route.request.url)
        if status == 'disconnect':
            return await route.abort('connectionreset')
        await route.fulfill(status=status, body=after, content_type='text/html')

    try:
        page = (await runner.session(jid))['page']
        await page.route('**/deliver', respond)
        await page.route('**/metrics', lambda route: route.fulfill(status=204))
        await page.set_content(f'{before}<form><button type="submit">Submit application</button></form>')
        await page.evaluate("""([send, html]) => document.querySelector('form').onsubmit = async event => {
            event.preventDefault();
            if (!send) { document.body.innerHTML = html; return; }
            const response = send === 'metrics-only' ? null : await fetch('/deliver', {method:'POST'}).catch(() => null);
            await fetch('/metrics', {method:'POST'});
            document.body.innerHTML = response ? await response.text() : html;
        }""", [status, after])
        target = next(c['id'] for c in (await runner.observe(jid))['controls'] if c['tag'] == 'button')
        result = await runner.action(jid, {'action': 'submit', 'target': target})
        assert len(posts) == int(status not in (None, 'metrics-only'))
        assert result == expected
        job = db.job(jid)
        assert bool(job['applied_at']) == (expected == 'confirmed')
        if expected == 'uncertain':
            assert job['submission_state'] == 'pending'
            assert not await runner.confirmed(jid, retained=True)
            assert not recovery.restart_reason(db, jid)
            with pytest.raises(ValueError, match='previous submission'):
                runner.reserve_submission(jid, url)
        if expected == 'validation':
            assert job['submission_state'] == 'none'
    finally:
        await runner.close()


@pytest.mark.parametrize('before,after,status', [
    ('', 'Thank you for applying', 500),
    ('Thanks for applying', 'Thanks for applying', 200),
    ('', 'Example confirmation: Thanks for applying', 200),
])
def test_saved_receipt_cannot_override_failure_or_reuse_old_copy(store, before, after, status):
    url = 'https://job-boards.greenhouse.io/example/jobs/123'
    jid, _ = store.upsert_job(dict(company='Example', title='Engineer', url=url,
                                   source='greenhouse:example', external_key='greenhouse:123',
                                   status='uncertain', submission_state='pending'))
    store.event('submitting', 'Started', jid)
    store.event('submission_observation', 'Before', jid, dict(stage='before_click', page_text=before))
    store.event('submission_observation', 'After', jid, dict(
        stage='click_returned', url=url + '/confirmation', page_text=after,
        responses=[dict(url=url, status=status)]))
    assert recovery.confirm_saved_receipts(store) == []
    assert store.job(jid)['submission_state'] == 'pending'


@pytest.mark.asyncio
async def test_email_receipt_during_screenshot_keeps_original_time_and_source(tmp_path, application_site, monkeypatch):
    from app.mail import classify_known_mail
    from test_contact_mail_update import receipt

    db, jid, doc = prepared_store(tmp_path, application_site[0])
    db.update_job(jid, company='Supabase', document_id=doc['id'])
    runner = browser.BrowserRunner(db, None, Gmail(db), allow_local=True)

    async def mail_arrives(**kwargs):
        receipt(db)
        classify_known_mail(db)
        return b''

    try:
        page = (await runner.session(jid))['page']
        await page.set_content('<form method="post" action="/submit"><button>Submit application</button></form>')
        target = next(c['id'] for c in (await runner.observe(jid))['controls'] if c['tag'] == 'button')
        monkeypatch.setattr(page, 'screenshot', mail_arrives)
        await runner.action(jid, {'action': 'submit', 'target': target})
        assert db.job(jid)['applied_at'] == db.one('SELECT received_at FROM message')['received_at']
        assert db.one("SELECT id FROM event WHERE kind='email_receipt'")
        assert not db.one("SELECT id FROM event WHERE kind='submitted'")
    finally:
        await runner.close()


@pytest.mark.asyncio
@pytest.mark.parametrize('started', [False, True])
async def test_reopened_page_is_not_evidence_for_an_interrupted_attempt(store, application_site, started):
    jid, _ = store.upsert_job(dict(company='Example', title='Engineer', url=application_site[0],
                                   status='uncertain', submission_state='pending'))
    if started:
        store.event('submitting', 'Started', jid)
        store.event('submission_observation', 'Before', jid, dict(stage='before_click', page_text='Application'))
    runner = browser.BrowserRunner(store, None, Gmail(store), allow_local=True)
    try:
        page = (await runner.session(jid))['page']
        await page.set_content('<h1>We received your application.</h1>')
        assert not await runner.confirmed(jid, retained=True)
        assert store.job(jid)['submission_state'] == 'pending'
    finally:
        await runner.close()


@pytest.mark.asyncio
@pytest.mark.parametrize('status,location,text,expected', [
    (200, '/result', 'Thanks for applying!', 'confirmed'),
    (500, '/result', 'Thanks for applying!', 'uncertain'),
    (200, '/jobs/987/confirmation', 'Thanks for applying!', 'uncertain'),
    (200, '/jobs/321/confirmation', 'We received your application for Product Designer.', 'uncertain'),
    (200, '/jobs/321/confirmation', 'We received your application for Backend Engineer.', 'confirmed'),
    (200, '/support/confirmation', 'Thanks for applying!', 'uncertain'),
    (200, '/result', 'Thanks for applying! Your support ticket was created.', 'uncertain'),
])
async def test_redirect_after_submit(tmp_path, application_site, monkeypatch, status, location, text, expected):
    db, jid, doc = prepared_store(tmp_path, application_site[0])
    db.update_job(jid, document_id=doc['id'])
    db.execute("UPDATE job SET source='greenhouse:fixture', external_key='greenhouse:321' WHERE id=?", (jid,))
    runner = browser.BrowserRunner(db, None, Gmail(db), allow_local=True)
    monkeypatch.setattr(browser, 'asyncio', SimpleNamespace(**{**vars(asyncio), 'sleep': lambda _: asyncio.sleep(.05)}))
    monkeypatch.setattr(captcha, 'solve', AsyncMock(return_value='blocked'))
    try:
        page = (await runner.session(jid))['page']
        def redirected(handler):
            handler.send_response(status)
            handler.send_header('Content-Type', 'text/html')
            handler.end_headers()
            handler.wfile.write(text.encode())

        monkeypatch.setattr(application_site[1], 'do_GET', redirected)
        await page.route('**/deliver', lambda route: route.fulfill(status=303, headers={'Location':location}))
        await page.set_content('<form method="post" action="/deliver"><button>Submit application</button></form>')
        target = next(c['id'] for c in (await runner.observe(jid))['controls'] if c['tag'] == 'button')
        result = await runner.action(jid, {'action': 'submit', 'target': target})
        assert page.url.endswith(location)
        assert (await page.locator('body').inner_text()).strip() == text
        assert result == expected
        assert db.job(jid)['submission_state'] == ('pending' if expected == 'uncertain' else 'confirmed')
    finally:
        await runner.close()


@pytest.mark.asyncio
async def test_native_receipt_is_compared_only_to_the_application_dialog(tmp_path, monkeypatch):
    from test_quick_apply import fixture_browser, LINKEDIN

    db, jid, runner, requests = await fixture_browser(tmp_path, monkeypatch, LINKEDIN)
    try:
        page = (await runner.session(jid))['page']
        await page.evaluate("""document.body.insertAdjacentHTML('afterbegin',
            '<aside>Example: Your application has been submitted.</aside>')""")
        await runner.run(jid)
        assert sum(method == 'POST' for method, *_ in requests) == 1
        assert db.job(jid)['submission_state'] == 'confirmed'
    finally:
        await runner.close()


@pytest.mark.asyncio
@pytest.mark.parametrize('before', [False, True])
async def test_failed_form_action_is_not_telemetry(tmp_path, application_site, monkeypatch, before):
    db, jid, doc = prepared_store(tmp_path, application_site[0])
    db.update_job(jid, document_id=doc['id'])
    runner = browser.BrowserRunner(db, None, Gmail(db), allow_local=True)
    monkeypatch.setattr(browser, 'asyncio', SimpleNamespace(**{**vars(asyncio), 'sleep': lambda _: asyncio.sleep(.05)}))
    monkeypatch.setattr(captcha, 'solve', AsyncMock(return_value='blocked'))
    try:
        page = (await runner.session(jid))['page']
        await page.route('**/analytics', lambda route: route.fulfill(status=429))
        await page.route('**/preview', lambda route: route.fulfill(
            status=201, body='<h1>Thank you for applying!</h1>', content_type='text/html'))
        await page.set_content('<form action="/analytics" method="post"><button>Submit application</button></form>')
        await page.evaluate("""before => document.querySelector('form').onsubmit = async event => {
            event.preventDefault();
            const send = () => fetch(event.target.action, {method:'POST', body:'resume=fictional'});
            if (before) await send();
            const preview = await fetch('/preview', {method:'POST'});
            if (!before) await send();
            document.body.innerHTML = await preview.text();
        }""", before)
        target = (await runner.observe(jid))['controls'][0]['id']
        assert await runner.action(jid, {'action': 'submit', 'target': target}) == 'uncertain'
        assert db.job(jid)['submission_state'] == 'pending'
    finally:
        await runner.close()


@pytest.mark.asyncio
async def test_background_frame_post_is_not_an_application(tmp_path, application_site, monkeypatch):
    db, jid, doc = prepared_store(tmp_path, application_site[0])
    db.update_job(jid, document_id=doc['id'])
    runner = browser.BrowserRunner(db, None, Gmail(db), allow_local=True)
    monkeypatch.setattr(browser, 'asyncio', SimpleNamespace(**{**vars(asyncio), 'sleep': lambda _: asyncio.sleep(.05)}))
    monkeypatch.setattr(captcha, 'solve', AsyncMock(return_value='blocked'))
    writes = []

    async def track(route):
        writes.append(route.request.url)
        await route.fulfill(status=200, body='ok', content_type='text/html')

    try:
        page = (await runner.session(jid))['page']
        await page.route('**/metrics', track)
        await page.set_content("""
            <form id="apply" method="post" action="/submit"><button>Submit application</button></form>
            <iframe hidden name="background"></iframe>
            <form hidden id="metrics" target="background" method="post" action="/metrics"></form>
            <script>document.querySelector('#apply').onsubmit = event => {
                event.preventDefault();
                document.querySelector('iframe').onload = () => document.querySelector('#apply').outerHTML = '<p>Thanks for applying!</p>';
                document.querySelector('#metrics').submit();
            }</script>""")
        target = (await runner.observe(jid))['controls'][0]['id']
        result = await runner.action(jid, {'action': 'submit', 'target': target})
        assert len(writes) == 1 and writes[0].endswith('/metrics')
        assert result == 'uncertain' and db.job(jid)['submission_state'] == 'pending'
    finally:
        await runner.close()

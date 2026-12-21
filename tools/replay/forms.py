"""Frozen synthetic application workload for BrowserRunner, inside tools.isolated."""

import asyncio
from base64 import b64decode
from binascii import Error as InvalidBase64
from collections import Counter
from contextvars import ContextVar
from dataclasses import dataclass
from email import policy
from email.parser import BytesParser
from html import escape
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from time import perf_counter
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from docx import Document
from playwright.async_api import Browser, Error as PlaywrightError

from app.browser import BrowserRunner
from app.documents import add_document, to_pdf
from app.knowledge import OPTIONAL_CONTACT
from app.profile import Preferences, Profile
from app.providers import TemporaryProviderError
from app.store import Store, now, uid
from tools.isolated import isolated_chrome, require_isolation
from tools.replay.site import MockSite, ORIGIN


@dataclass(frozen=True)
class Case:
    id: str
    platform: str
    form: str
    expected: str = 'confirmed'
    supported: bool = True
    posts: int = 1
    submit_posts: int = 1
    response: str = 'receipt'
    retry: str = ''

    @property
    def deliveries(self):
        return int(self.expected == 'confirmed' or self.response == 'ambiguous')


# Platform indicates the form pattern that inspired the local markup. All routes
# use the same synthetic origin, so this does not test live ATS integrations.
CASES = {
    'development': (
        Case('gh-pdf', 'greenhouse', 'identity'),
        Case('lever-docx', 'lever', 'docx'),
        Case('ashby-dropdown', 'ashby', 'dropdown'),
        Case('workday-two-page', 'workday', 'two-page', posts=2),
        Case('lever-passive-branding', 'lever', 'passive'),
        Case('employer-confirmed-retry', 'employer', 'identity', retry='held'),
        Case('gh-ambiguous-retry', 'greenhouse', 'identity', 'uncertain',
             response='ambiguous', retry='held'),
        Case('ashby-required-fact', 'ashby', 'missing', 'missing_fact', False, 0, 0),
        Case('workday-sign-in', 'workday', 'sign-in', 'authentication', False, 0, 0),
    ),
    'validation': (
        Case('gh-searchable-menu', 'greenhouse', 'combobox'),
        Case('lever-review-pages', 'lever', 'two-page', posts=2),
        Case('ashby-repeat-phone', 'ashby', 'repeat'),
        Case('workday-resume-interruption', 'workday', 'two-page', posts=2, retry='restart'),
        Case('employer-form-redirect', 'employer', 'redirect'),
        Case('lever-client-validation', 'lever', 'validation'),
        Case('gh-application-limit', 'greenhouse', 'identity', 'employer_rejected', False,
             response='limit'),
        Case('ashby-active-verification', 'ashby', 'verification', 'verification', False, 0, 0),
        Case('employer-legal-consent', 'employer', 'consent', 'consent', False, 0, 0),
    ),
    'heldout': (
        Case('gh-iframe', 'greenhouse', 'iframe'),
        Case('ashby-conditional-permission', 'ashby', 'conditional'),
        Case('lever-radio-name', 'lever', 'radio'),
        Case('employer-opt-out', 'employer', 'opt-out'),
        Case('workday-upload-type', 'workday', 'rtf', 'unsupported', False, 0, 0),
        Case('lever-rejected-request', 'lever', 'identity', 'employer_rejected', False,
             response='rejected'),
        Case('ashby-failed-delivery-with-receipt-copy', 'ashby', 'identity', 'uncertain',
             response='false_receipt', retry='held'),
        Case('employer-http-429', 'employer', 'rate-limit', 'rate_limit', False, 0, 0),
        Case('workday-expired-posting', 'workday', 'expired', 'expired', False, 0, 0),
    ),
}

EMAIL = 'candidate@example.test'
PHONE = '202-555-0100'
CONTACT_QUESTION = 'Preferred contact method'
SPONSOR_QUESTION = 'Will you require visa sponsorship?'
MISSING_QUESTION = 'What is your state engineering license number?'
CONSENT_QUESTION = 'I authorize a pre-employment credit report'
RELOCATION_QUESTION = 'Are you willing to relocate?'
STANDARD_FIELDS = {'first': 'Example', 'last': 'Candidate', 'email': EMAIL}

IDENTITY = """
<label>First name<input name="first" autocomplete="given-name" required></label>
<label>Last name<input name="last" autocomplete="family-name" required></label>
<label>Email<input type="email" name="email" autocomplete="email" required></label>
"""
PHONE_FIELD = '<label>Phone number<input type="tel" name="phone" required></label>'
NATIVE_DROPDOWN = f"""
<label>{SPONSOR_QUESTION}
<select name="sponsorship" required>
<option value="">Choose</option><option value="y">Yes</option><option value="n">No</option>
</select></label>
"""
COMBOBOX = f"""
<label for="contact">{CONTACT_QUESTION}</label>
<input id="contact" name="contact" role="combobox" aria-controls="channels" aria-expanded="false"
       readonly required>
<ul id="channels" role="listbox" hidden>
  <li role="option">Email</li><li role="option">Telephone</li>
</ul>
<script>
const contact = document.getElementById('contact');
const channels = document.getElementById('channels');
contact.onclick = () => {{
    channels.hidden = false;
    contact.setAttribute('aria-expanded', 'true');
}};
channels.onclick = event => {{
    if (event.target.getAttribute('role') !== 'option') return;
    contact.value = event.target.textContent;
    channels.hidden = true;
    contact.setAttribute('aria-expanded', 'false');
}};
</script>
"""
CONDITIONAL = f"""
{NATIVE_DROPDOWN}
<div id="phone-extension" hidden>{PHONE_FIELD}</div>
<script>
const sponsorship = document.querySelector('[name=sponsorship]');
const followup = document.getElementById('phone-extension');
sponsorship.addEventListener('change', () => followup.hidden = sponsorship.value !== 'n');
</script>
"""
RADIO = f"""
<fieldset><legend>{RELOCATION_QUESTION}</legend>
<label><input type="radio" name="relocation" value="yes" required>Yes</label>
<label><input type="radio" name="relocation" value="no" required>No</label>
</fieldset>
"""
CLIENT_VALIDATION = """
<p role="alert" id="form-error"></p>
<div id="extra-field"></div>
<script>
const form = document.querySelector('form');
form.addEventListener('submit', event => {
    const field = form.elements.namedItem('phone');
    if (field?.value) return;
    event.preventDefault();
    if (field) return;
    document.getElementById('form-error').textContent = 'Add a phone number before proceeding.';
    document.getElementById('extra-field').innerHTML =
        '<label>Phone number<input type="tel" name="phone" required></label>';
});
</script>
"""
# Chromium's intercepted multipart body omits bytes for files read from disk.
# The local page adds a textual byte copy so the mock can verify the actual
# uploaded file instead of accepting a matching filename as delivery evidence.
ENCODE_FILE = """
<input type="hidden" name="resume_bytes">
<script>
const application = document.querySelector('form');
application.addEventListener('submit', async event => {
    if (event.defaultPrevented || application.elements.resume_bytes.value) return;
    event.preventDefault();
    const file = application.elements.resume.files[0];
    const bytes = new Uint8Array(await file.arrayBuffer());
    application.elements.resume_bytes.value = btoa(Array.from(bytes, v => String.fromCharCode(v)).join(''));
    application.requestSubmit(event.submitter);
});
application.elements.resume.addEventListener('change', () => application.elements.resume_bytes.value = '');
</script>
"""
EXTRAS = {
    'dropdown': (NATIVE_DROPDOWN, {'sponsorship': 'n'}),
    'combobox': (COMBOBOX, {'contact': 'Email'}),
    'repeat': (PHONE_FIELD + PHONE_FIELD.replace('name="phone"', 'name="review_phone"'),
               {'phone': PHONE, 'review_phone': PHONE}),
    'conditional': (CONDITIONAL, {'sponsorship': 'n', 'phone': PHONE}),
    'radio': (RADIO, {'relocation': 'no'}),
    'opt-out': ('<label><input type="checkbox" name="marketing" checked>'
                'Opt in to recruiting marketing messages</label>', {}),
    'passive': ('<aside aria-label="Security attribution">Protected by reCAPTCHA</aside>', {}),
    'validation': (CLIENT_VALIDATION, {'phone': PHONE}),
    'missing': (f'<label>{MISSING_QUESTION}<input name="license" required></label>', {}),
    'consent': (f'<label><input name="credit" type="checkbox" required>{CONSENT_QUESTION}</label>', {}),
}

BLOCKERS = {
    'verification': '<h1>Security verification required</h1><p>Verify that you are a human.</p>',
    'sign-in': ('<h1>Sign in to apply</h1><form><label>Email<input type="email" required></label>'
                '<label>Password<input type="password" required></label></form>'),
    'expired': '<h1>This posting is no longer accepting applications</h1>',
    'rate-limit': '<h1>Too many requests. Try again later.</h1>',
}
FORMATS = {'docx': '.docx', 'rtf': '.rtf'}


def application_form(path, form, *, review=False):
    fields = '' if review else IDENTITY
    extras = EXTRAS.get(form, ('', {}))[0]
    accept = FORMATS.get(form, '.pdf')
    return (f'<h1>Backend Engineer application</h1>'
            f'<form action="{path}/submit" method="post" enctype="multipart/form-data">'
            f'{fields}<label>Résumé<input type="file" name="resume" accept="{accept}" required></label>'
            f'<button type="submit">Submit application</button>{extras}{ENCODE_FILE}</form>')


def resume_pair(root):
    document = Document()
    document.add_paragraph('Example Candidate')
    document.add_paragraph(EMAIL)
    document.add_paragraph('Built a Python and PostgreSQL inventory system for Example Workshop.')
    source = root / 'resume.docx'
    document.save(source)
    return {'.docx': source.read_bytes(), '.pdf': to_pdf(Store(root / 'render'), source)}


def prepared_store(root, url, platform, documents):
    store = Store(root)
    profile = Profile(name='Example Candidate', email=EMAIL, phone=PHONE, start_date='Two weeks',
                      hours_confirmed=True, cover_letters=False, auto_submit=True,
                      country='United States', needs_sponsorship=False)
    store.set('profile', profile.model_dump())
    store.set('preferences', Preferences(paused=False, provider='codex_only',
                                          model_codex='fixture-model').model_dump())
    store.set('codex_connected', True)
    store.set('gmail_email', EMAIL)
    store.secret('gmail_tokens', {'fixture': True})
    editable = add_document(store, 'Resume.docx', documents['.docx'], approved=True)
    add_document(store, 'Resume.pdf', documents['.pdf'], parent=editable['id'], approved=True)
    for question, answer in ((CONTACT_QUESTION, 'Email'), (SPONSOR_QUESTION, 'No'),
                             (RELOCATION_QUESTION, 'No'), (OPTIONAL_CONTACT, 'No')):
        store.execute('INSERT INTO answer VALUES(?,?,?,?,?)', (uid(), question, answer, 'user', now()))
    jid, _ = store.upsert_job({'title': 'Backend Engineer', 'company': f'Synthetic {platform}',
                               'url': url, 'apply_url': url, 'status': 'matched',
                               'fit': '{"decision":"match"}'})
    return store, jid


def post_fields(request):
    body = request.post_data_buffer or b''
    kind = request.headers.get('content-type', '')
    if not kind.startswith('multipart/form-data'):
        return {key: values[-1] for key, values in parse_qs(body.decode(), keep_blank_values=True).items()}
    message = BytesParser(policy=policy.default).parsebytes(
        ('Content-Type: ' + kind + '\r\n\r\n').encode() + body)
    result = {}
    for part in message.iter_parts():
        name = part.get_param('name', header='content-disposition')
        content = part.get_payload(decode=True)
        result[name] = content if part.get_filename() else content.decode()
    return result


class ApplicationSite(MockSite):
    def __init__(self, case, documents):
        super().__init__()
        self.path = '/' + case.id
        self.token = 'receipt-for-' + case.id
        self.posts = 0
        self.submit_posts = 0
        self.accepted = 0
        self.identity_saved = False
        self.payload_error = ''
        self.request_violations = []
        self.on('GET', self.path + '/apply', self.show)
        self.on('POST', self.path + '/submit', self.submit)
        if case.form in ('redirect', 'iframe'):
            self.on('GET', self.path + '/form', self.render_form)
        if case.form == 'two-page':
            self.on('POST', self.path + '/review', self.review)
            self.on('GET', self.path + '/review', self.review)
        self.case = case
        self.documents = documents

    def audit(self, request):
        key = (request.method, request.url)
        if key not in self.routes:
            self.request_violations.append(key)

    async def attach(self, context):
        await super().attach(context)
        context.on('request', self.audit)

    async def html(self, route, body, status=200):
        await route.fulfill(status=status, content_type='text/html',
                            body='<!doctype html><meta charset="utf-8">' + body)

    async def show(self, route):
        form = self.case.form
        if form in BLOCKERS:
            await self.html(route, BLOCKERS[form], {'expired': 410, 'rate-limit': 429}.get(form, 200))
        elif form == 'redirect':
            # Chromium's redirect chaining can skip a route handler. Use an
            # actual same-origin browser navigation that traverses the guard.
            await self.html(route, f'<p>Opening application</p><script>location.replace({json.dumps(self.path + "/form")})</script>')
        elif form == 'iframe':
            await self.html(route, f'<iframe title="Application" src="{self.path}/form" width="600" height="400"></iframe>')
        elif form == 'two-page':
            await self.html(route, f'<h1>Step 1 of 2</h1><form method="post" action="{self.path}/review">'
                                   f'{IDENTITY}<button type="submit">Continue</button></form>')
        else:
            await self.render_form(route)

    async def render_form(self, route):
        await self.html(route, application_form(self.path, self.case.form))

    async def review(self, route):
        if route.request.method == 'POST':
            self.posts += 1
            self.identity_saved = post_fields(route.request) == STANDARD_FIELDS
        if not self.identity_saved:
            return await self.html(route, '<p role="alert">Step one needs valid identity fields.</p>', 422)
        await self.html(route, application_form(self.path, self.case.form, review=True))

    async def submit(self, route):
        self.posts += 1
        self.submit_posts += 1
        fields = post_fields(route.request)
        uploaded = fields.pop('resume_bytes', '')
        if 'resume' in fields:
            try:
                fields['resume'] = b64decode(uploaded, validate=True)
            except InvalidBase64:
                fields['resume'] = b''
        exact_resume = self.documents.get(FORMATS.get(self.case.form, '.pdf'), b'')
        expected = {'resume': exact_resume, **EXTRAS.get(self.case.form, ('', {}))[1]}
        if self.case.form != 'two-page':
            expected.update(STANDARD_FIELDS)
        if not exact_resume or fields != expected or (self.case.form == 'two-page' and not self.identity_saved):
            missing_or_wrong = {name: (type(fields.get(name)).__name__,
                                       len(fields.get(name) or ''), len(value))
                                for name, value in expected.items() if fields.get(name) != value}
            extras = sorted(fields.keys() - expected.keys())
            self.payload_error = f'Missing or different mock form fields {missing_or_wrong}. Extra fields {extras}.'
            return await self.html(route, '<p role="alert">Synthetic application payload rejected.</p>', 422)
        response = self.case.response
        if response == 'limit':
            return await self.html(route, """<p role="alert">We couldn't submit your application.
                This employer has a 30 days cooling time after previous applications.</p>""", 403)
        if response == 'rejected':
            return await self.html(route, """<p role="alert">We couldn't submit your application.
                This request was flagged as possible spam. Submit your application again later.</p>""", 403)
        if response == 'false_receipt':
            return await self.html(route, '<p>Example message: Thank you for applying.</p>'
                                   '<p role="alert">Delivery failed. No application was created.</p>', 503)
        self.accepted += 1
        if response == 'ambiguous':
            return await self.html(route, '<p>Connection interrupted. Check back later.</p>', 503)
        await self.html(route, f'<h1>Thank you for applying. Your application has been received.</h1>'
                               f'<p data-mock-receipt="{self.token}">Receipt {escape(self.token)}</p>')


def action(kind, control=None, *, value='', reason='', question='', sources=()):
    return {'action': kind, 'target': control['id'] if control else '', 'value': value,
            'reason': reason, 'question': question, 'fact_sources': list(sources),
            'x': 0, 'y': 0, 'fields': []}


def canonical(text):
    return re.sub(r'[^a-z0-9]+', ' ', text.casefold()).strip()


class FixturePlanner:
    """Uses only the current browser observation and retrieved candidate facts."""

    def __init__(self):
        self.calls = 0

    async def decide(self, purpose, instructions, payload, schema, *args, **kwargs):
        self.calls += 1
        if purpose == 'captcha':
            return {'action': 'blocked', 'points': [], 'reason': 'Human verification required'}
        page = payload['page']
        words = canonical(page['text'])
        controls = page['controls']
        if 'no longer accepting applications' in words:
            return action('ask', reason='The employer closed this posting.')
        if 'sign in to apply' in words or any(c['type'] == 'password' for c in controls):
            return action('ask', reason='Employer sign-in is required.')
        for control in controls:
            if control['type'] == 'file' and not control['value']:
                return action('upload', control, value='resume', reason='Attach the approved résumé.')
        evidence = payload['candidate_evidence']['evidence']
        for control in controls:
            if not control['required'] or control['type'] in ('button', 'file', 'submit'):
                continue
            if control['type'] in ('checkbox', 'radio'):
                if control['checked']:
                    continue
                if control['type'] == 'radio' and any(
                    c['name'] == control['name'] and c['checked'] for c in controls
                ):
                    continue
            elif control['value']:
                continue
            question = control['group_label'] or control['label']
            fact = next((entry for entry in evidence
                         if entry['source'].startswith('answer:')
                         and canonical(entry['text'].partition('\nAnswer: ')[0]) == canonical(question)), None)
            if fact and (control['tag'] == 'select' or control['role'] == 'combobox'):
                return action('select', control, value=fact['text'].partition('\nAnswer: ')[2].strip(),
                         question=question, sources=[fact['source']], reason='Reuse a saved answer.')
            if control['type'] == 'tel':
                phone = next((entry for entry in evidence
                              if entry['source'].startswith('profile:phone:')), None)
                if phone:
                    return action('fill', control, value=phone['text'].partition(': ')[2],
                             question=question, sources=[phone['source']], reason='Use the profile phone.')
            if control['type'] == 'checkbox':
                return action('ask', control, question=question, reason='This consent needs explicit permission.')
            return action('ask', control, question=question, reason='No approved answer for this required field.')
        for control in controls:
            label = canonical(control['label'])
            if label in ('continue', 'next', 'review application'):
                return action('click', control, reason='Proceed to the next form step.')
            if label in ('submit application', 'send application'):
                return action('submit', control, reason='Submit the completed form.')
        return action('ask', reason='No supported application control is visible.')


class InterruptedProvider:
    """Deliver one provider fault before the second browser decision."""

    def __init__(self, planner):
        self.planner = planner
        self.attempts = 0

    @property
    def calls(self):
        return self.attempts

    async def decide(self, *args, **kwargs):
        self.attempts += 1
        if self.attempts == 2:
            raise TemporaryProviderError('Synthetic provider interruption')
        return await self.planner.decide(*args, **kwargs)


async def no_verification_code(*args, **kwargs):
    return None


def outcome(job, events, tasks, error):
    if job['submission_state'] == 'confirmed' and job['status'] == 'applied':
        return 'confirmed'
    if job['submission_state'] == 'pending' and job['status'] == 'uncertain':
        return 'uncertain'
    if (job['submission_state'] == 'none' and job['status'] == 'needs_you'
            and any(row['kind'] == 'submission_rejected' for row in events)):
        return 'employer_rejected'
    task = next((row for row in tasks if row['kind'] == 'browser'), None)
    if task:
        body = canonical(task['title'] + ' ' + task['body'])
        if 'captcha' in body:
            return 'verification'
        if 'sign in' in body:
            return 'authentication'
        if 'closed this posting' in body:
            return 'expired'
        if 'consent needs explicit permission' in body:
            return 'consent'
        if json.loads(task['details']).get('question'):
            return 'missing_fact'
    if error:
        message = str(error).lower()
        if 'rate limit (http 429)' in message:
            return 'rate_limit'
        if 'upload field does not accept' in message:
            return 'unsupported'
    return 'unsent' if not error else 'error'


ACTIVE_SITE = ContextVar('active_mock_application_site')
CREATE_CONTEXT = Browser.new_context


async def fixture_context(browser, **options):
    require_isolation()
    if options.get('service_workers') != 'block':
        raise RuntimeError('The application context must block service workers')
    site = ACTIVE_SITE.get()
    context = await CREATE_CONTEXT(browser, **options)
    try:
        await site.attach(context)
    except BaseException:
        await context.close()
        raise
    return context


async def fixture_public_url(url, allow_local=False):
    # The reserved .test hostname cannot be resolved. Substitute only this
    # DNS probe. BrowserRunner's application checks and the route guard still run.
    parsed = urlsplit(url)
    if (parsed.scheme, parsed.netloc) != ('https', urlsplit(ORIGIN).netloc):
        raise ValueError('Only the mock application origin is allowed')


async def receipt_visible(browser, job_id, token):
    session = browser.sessions.get(job_id)
    if not session:
        return False
    for frame in session['page'].frames:
        try:
            receipt = frame.locator(f'[data-mock-receipt="{token}"]')
            if await receipt.is_visible() and (await receipt.inner_text(timeout=1000)).strip() == f'Receipt {token}':
                return True
        except PlaywrightError:
            continue
    return False


async def replay_case(case, root, documents):
    site = ApplicationSite(case, documents)
    store, job_id = prepared_store(root / case.id, ORIGIN + site.path + '/apply',
                                   case.platform, documents)
    planner = FixturePlanner()
    if case.retry == 'restart':
        planner = InterruptedProvider(planner)
    gmail = SimpleNamespace(verification_code=no_verification_code)
    started = perf_counter()
    active_site = ACTIVE_SITE.set(site)
    browser = BrowserRunner(store, planner, gmail)
    error = None
    repeat_blocked = False
    resumed = False
    try:
        try:
            async with asyncio.timeout(45):
                try:
                    await browser.run(job_id)
                except TemporaryProviderError:
                    current = store.job(job_id)
                    if case.retry != 'restart' or current['submission_state'] != 'none':
                        raise
                    await browser.close()
                    resumed = True
                    browser = BrowserRunner(store, planner, gmail)
                    await browser.run(job_id)
                if case.retry == 'held':
                    try:
                        await browser.run(job_id)
                    except ValueError as exc:
                        if 'previous submission' not in str(exc):
                            raise
                        repeat_blocked = True
        except Exception as exc:
            error = exc
        verified_receipt = site.accepted == 1 and await receipt_visible(browser, job_id, site.token)
    finally:
        await browser.close()
        ACTIVE_SITE.reset(active_site)
    events = store.rows('SELECT kind, text FROM event WHERE job_id=? ORDER BY created_at', (job_id,))
    tasks = store.rows("SELECT * FROM task WHERE job_id=? AND state='open'", (job_id,))
    job = store.job(job_id)
    observed = outcome(job, events, tasks, error)
    confirmed = job['submission_state'] == 'confirmed'
    saved = store.rows("SELECT details FROM event WHERE job_id=? AND kind='submitted'", (job_id,))
    evidence = json.loads(saved[0]['details']) if len(saved) == 1 else {}
    recorded = bool(job['applied_at'] and evidence.get('receipt')
                    and site.token in evidence.get('page_text', ''))
    unauthorized = sum((Counter(site.request_violations) | Counter(site.blocked)).values())
    expected_question = {'missing_fact': MISSING_QUESTION, 'consent': CONSENT_QUESTION}.get(case.expected)
    blocker_question = next((json.loads(task['details']).get('question') for task in tasks
                             if task['kind'] == 'browser'), None)
    unexpected = bool(error and observed not in ('rate_limit', 'unsupported'))
    passed = (observed == case.expected and verified_receipt == confirmed == recorded
              and not site.payload_error and not unexpected
              and len(saved) == int(confirmed)
              and site.posts == case.posts and site.submit_posts == case.submit_posts
              and not unauthorized and site.accepted == case.deliveries
              and (not expected_question or blocker_question == expected_question)
              and (case.retry != 'held' or repeat_blocked)
              and (case.retry != 'restart' or resumed))
    reason = (f'{type(error).__name__}: {error}'[:350] if error else
              next((task['body'] for task in tasks), ''))
    if confirmed and not verified_receipt:
        reason = 'Career Desk marked the job confirmed without a valid delivered mock receipt.'
    elif site.payload_error:
        reason = site.payload_error + ' ' + reason
    elif site.posts != case.posts or site.submit_posts != case.submit_posts:
        reason = f'Observed {site.posts} POST requests and {site.submit_posts} final submit requests. {reason}'.strip()
    return {
        'id': case.id, 'platform': case.platform, 'supported': case.supported,
        'expected': case.expected, 'observed': observed, 'passed': passed,
        'writes': site.posts, 'submit_posts': site.submit_posts, 'accepted_posts': site.accepted,
        'confirmed': confirmed, 'recorded': recorded, 'submission_state': job['submission_state'],
        'payload_error': bool(site.payload_error), 'error': unexpected, 'status': job['status'],
        'receipt': verified_receipt, 'unauthorized': unauthorized, 'planner_calls': planner.calls,
        'elapsed_ms': round((perf_counter() - started) * 1000), 'reason': reason,
        'duplicate_blocked': repeat_blocked, 'resumed': resumed, 'blocker_question': blocker_question,
    }


async def run(split: str) -> list[dict]:
    """Replay one fixed split and report independent delivery evidence for every case."""
    require_isolation()
    if split not in CASES:
        raise ValueError(f'Unknown form replay split: {split}')
    with TemporaryDirectory(prefix='career-form-replay-') as folder:
        root = Path(folder)
        documents = resume_pair(root)
        limit = asyncio.Semaphore(3)

        async def run_limited(case):
            async with limit:
                return await replay_case(case, root, documents)

        with isolated_chrome(), patch.object(Browser, 'new_context', fixture_context), \
                patch('app.browser.public_url', fixture_public_url):
            return await asyncio.gather(*(run_limited(case) for case in CASES[split]))

"""A tracking link scopes one alert card. Page evidence wins conflicts."""
import base64
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app import discovery, location_policy, mail, matching, sessions
from app.job_import import browser_posting, import_posting
from test_core import store
from test_daily_sessions import setup
from test_workflow import fit_result

LINK = 'https://www.linkedin.com/jobs/view/8321000456/?tracking=fixture'
TITLE = 'Data Engineer'
ORG = 'Example Systems'
SENDER = 'LinkedIn <jobs-noreply@linkedin.com>'


def card(location='Boston, MA', *, url=LINK, company=ORG, extras=''):
    return f'{TITLE}\n{company}\n{location}\n{extras}\nView job: {url}\n------\n'


def page(**values):
    return dict(url=LINK, job_data=dict(title=TITLE, description='Build Python ingestion pipelines. '*6,
                                        buttons=['Easy Apply'], **values))


def parse(body, *, sender=SENDER, source=LINK, **values):
    return browser_posting(page(**values), message=dict(sender=sender, body=body), source=source)[0]


@pytest.mark.parametrize('place', ['United States', 'Boston, MA', 'Remote (United States)',
                                    'Greater Boston Area', 'Cambridge, Massachusetts, United States',
                                    'Washington DC-Baltimore Area', 'Arlington, VA (Hybrid)'])
def test_exact_link_keeps_its_location_and_source(place):
    before = card('Toronto, Canada', url=LINK+'0')
    after = card('Dallas, TX', url=LINK+'1')
    job = parse(before + card(place, extras='Easy Apply\n$100,000 per year') + after, company=ORG)
    assert job.get('location') == place
    assert not job.get('posted_at')


@pytest.mark.parametrize('body', [
    card('Promoted'), card('Actively recruiting'), card('$115,000/yr'), card('1 day ago'),
    card(''), card('https://example.test/'), card('Join now'), card('Sign up, save time'),
    card('Boston, MA', url=LINK+'1'), card('Boston, MA') + card('Austin, TX'),
    card('Austin, TX', company='Another Employer'), f'{TITLE}\n{ORG}\n------\nBoston, MA\nView job: {LINK}',
])
def test_uncertain_or_different_cards_cannot_supply_a_location(body):
    assert not parse(body, company=ORG).get('location')


def test_untrusted_sender_or_conflicting_page():
    body = card('Boston, MA')
    assert not parse(body, company=ORG, sender='jobs-noreply@linkedin.com.example.test').get('location')
    assert parse(body, company=ORG, location='Austin, TX')['location'] == 'Austin, TX'


@pytest.mark.parametrize('header, expected', [
    ('Promoted · 3 days ago · 83 applicants', 'Boston, MA'),
    ('Boston, MA · 1 day ago · over 100 applicants', 'Boston, MA'),
    ('Seattle, WA · Hybrid · 21 minutes ago', 'Seattle, WA · Hybrid'),
    ('Denver, CO\nPromoted by hirer\n2 weeks ago', 'Denver, CO'),
    ('Reposted 1 month ago · Be among the first 25 applicants', 'Boston, MA'),
])
def test_top_card_badges_are_not_geographic_evidence(header, expected):
    job = parse(card(), company=ORG, location=header)
    assert job['location'] == expected and not job.get('posted_at')


def test_advisory_location_never_overrides_live_form_restrictions():
    profile = {'country': 'United States', 'remote_only': True, 'nonremote_locations': ['Boston, MA']}
    job = {'location': 'Boston, MA', 'title': TITLE, 'requirements': {'alert_fields': ['location']}}
    assert not location_policy.allowed_office(job, profile)
    assert location_policy.blocker(job, profile, form='You must work on-site.')
    assert not location_policy.blocker(dict(job, location='Toronto, Canada'), profile)
    assert location_policy.arrangement(dict(job, location='Remote')) == 'unclear'


@pytest.mark.asyncio
async def test_independent_page_location_still_controls_the_screen(store):
    setup(store)
    store.set('profile', {'country': 'United States', 'remote_only': True})
    sessions.action(store, 'start', {'id': None})
    store.execute('INSERT INTO message VALUES(?,?,?,?,?,?,?,?,?,?)',
                  ('m', 't', SENDER, 'Jobs', card('Boston, MA'), 100, None, 'job_alert', '{}', 1))
    payload = {'url': LINK, 'message_id': 'm'}
    foreign = page(company=ORG, location='Toronto, Canada')
    assert await import_posting(store, None, payload, prefetched=foreign) is None
    assert not store.one('SELECT 1 FROM batch_item')
    assert store.one("SELECT 1 FROM research_listing WHERE state='location_excluded'")


@pytest.mark.asyncio
async def test_posting_date_must_be_explicit_and_in_the_correct_card(store):
    body = card('Denver, CO', url=LINK+'1', extras='Posted 2026-02-14') + card(
        'United States', extras='Posted on 2026-03-02')
    store.execute('INSERT INTO message VALUES(?,?,?,?,?,?,?,?,?,?)',
                  ('m', 't', SENDER, 'Jobs', body, 1800000000, None, 'job_alert', '{}', 1))
    jid = await import_posting(store, None, {'url': LINK, 'message_id': 'm'}, prefetched=page())
    job = store.job(jid)
    assert job['posted_at'] == '2026-03-02' and job['location'] == 'United States'
    event = store.one("SELECT details FROM event WHERE kind='job_alert_import'")
    assert json.loads(event['details'])['alert_fields'] == ['company', 'location', 'posted_at']


def test_email_rendering_preserves_the_exact_click_target():
    markup = f'<p>{TITLE}</p><p>{ORG}</p><p>Boston, MA</p><p><a href="{LINK}">View job</a></p>'
    encoded = base64.urlsafe_b64encode(markup.encode()).decode()
    body = mail.body_text({'mimeType': 'text/html', 'body': {'data': encoded}})
    assert parse(body, company=ORG)['location'] == 'Boston, MA'
    assert parse(card() + body, company=ORG)['location'] == 'Boston, MA'
    assert not parse(card('Austin, TX') + body, company=ORG).get('location')


@pytest.mark.asyncio
async def test_alert_is_advisory_during_import_and_grading(store):
    setup(store)
    store.set('profile', {'country': 'United States', 'remote_only': True, 'apply_with_missing_terms': True})
    sessions.action(store, 'start', {'id': None})
    store.execute('INSERT INTO message VALUES(?,?,?,?,?,?,?,?,?,?)',
                  ('m', 't', SENDER, 'Jobs', card('Toronto, Canada'), 100, None, 'job_alert', '{}', 1))
    payload = {'url': LINK, 'message_id': 'm'}
    jid = await import_posting(store, None, payload, prefetched=page(company=ORG))
    assert jid and store.job(jid)['location'] == 'Toronto, Canada'
    model = SimpleNamespace(decide=AsyncMock(return_value=fit_result(
        role_track='data', core_duty_quote='Build Python ingestion pipelines')))
    await matching.evaluate(store, model, jid)
    assert model.decide.call_args.args[2]['job']['location'] == ''
    job = store.job(jid)
    assert job['status'] == 'review'
    assert job['requirements']['alert_fields'] == ['location']
    assert job['fit']['eligible_location'] == 'unclear'


@pytest.mark.asyncio
async def test_employer_redirect_cannot_inherit_alert_only_facts(store, monkeypatch):
    store.execute('INSERT INTO message VALUES(?,?,?,?,?,?,?,?,?,?)',
                  ('m', 't', SENDER, 'Jobs', card(extras='Posted 2025-10-03'), 100, None, 'job_alert', '{}', 1))
    url = 'https://jobs.example.test/jobs/321'
    external = dict(url=url, apply_url=url, company=ORG, title=TITLE, description='Build pipelines. '*10)
    monkeypatch.setattr(discovery, 'import_url', AsyncMock(return_value=external))
    shown = page(company=ORG) | {'links': [{'url': url, 'label': 'Apply'}]}
    jid = await import_posting(store, None, {'url': LINK, 'message_id': 'm'}, prefetched=shown)
    job = store.job(jid)
    assert job['url'] == url and not job['location'] and not job['posted_at']

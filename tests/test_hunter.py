import asyncio
import logging
from datetime import UTC, datetime, timedelta
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest

from app import hunter
from app.store import Store

pytestmark = pytest.mark.asyncio
PERSON = {'name': 'Jo Doe', 'company': 'Example Inc.', 'notes': 'Private notes'}
KEY = 'test-only'
VALID = {
    'first_name': 'Jo', 'last_name': 'Doe', 'company': 'Example',
    'email': 'jo@example.com', 'domain': 'example.com', 'verification': {'status': 'valid'},
    'provenance': 'found', 'sources': [{'uri': 'https://example.com/people/jo', 'still_on_page': True}],
}


def account(remaining=50, *, kind='credits', size=50.0, days=10, plan='Free'):
    return {'plan_name':plan, 'reset_date':(datetime.now(UTC).date()+timedelta(days=days)).isoformat(),
            'requests':{kind:{'available':size, 'used':size-remaining, 'remaining':remaining}}}


@pytest.fixture
def store(tmp_path):
    store = Store(tmp_path/'private')
    store.secret('hunter_key', KEY)
    return store


@pytest.fixture
def respond(monkeypatch, store):
    def setup(response, *, status=None):
        calls = []

        def send(request):
            calls.append(request)
            assert request.method == 'GET'
            assert request.headers['X-API-KEY'] == KEY
            assert KEY not in str(request.url)
            if request.url.path == '/v2/account':
                if isinstance(status, Exception):
                    raise status
                return httpx.Response(200, json={'data': account() if status is None else status})
            if isinstance(response, Exception):
                raise response
            return response

        monkeypatch.setattr(httpx, 'AsyncHTTPTransport', lambda: httpx.MockTransport(send))
        return calls

    return setup


async def test_account_validation_uses_only_free_endpoint(store, respond):
    calls = respond(None)
    assert await hunter.validate(KEY) is None
    assert [str(c.url) for c in calls] == ['https://api.hunter.io/v2/account']


async def test_lookup_sends_minimum_fields_and_does_not_log_contacts(store, respond, caplog):
    caplog.set_level(logging.INFO)
    calls = respond(httpx.Response(200, json={'data': VALID}))
    result = await hunter.find(store, KEY, PERSON)
    assert result == {'address': 'jo@example.com', 'source_url': 'https://example.com/people/jo',
                      'quote': 'Hunter · Public'}
    assert [c.url.path for c in calls] == ['/v2/account', '/v2/email-finder']
    url = calls[1].url
    assert str(url).split('?')[0] == 'https://api.hunter.io/v2/email-finder'
    assert dict(url.params) == {'full_name': 'Jo Doe', 'company': 'Example Inc.',
                                'verification_status': 'valid', 'max_duration': '6'}
    assert all(s not in caplog.text for s in ('Jo', 'Doe', 'Example', KEY, 'jo@example.com'))


@pytest.mark.parametrize('change', [
    {'first_name': 'Jan'}, {'last_name': 'Roe'}, {'company': 'Example Services'},
    {'email': 'support@example.com'}, {'email': 'jo@gmail.com', 'domain': 'gmail.com'},
    {'email': 'jo@other.org'}, {'email': 'jo@bad..org', 'domain': 'bad..org'},
    {'accept_all': True}, {'verification': None}, {'verification': {'status': 'unknown'}},
    {'verification': {'status': 'accept_all'}}, {'provenance': 'previously_found'}, {'email': None},
])
async def test_uncertain_or_mismatched_result_is_omitted(store, respond, change):
    respond(httpx.Response(200, json={'data': {**VALID, **change}}))
    assert await hunter.find(store, KEY, PERSON) is None


@pytest.mark.parametrize('provenance,uri,label', [
    ('inferred', 'https://example.org/article', 'Inferred'),
    ('found', 'javascript:alert(0)', 'Public'),
    ('found', 'https://example.com@other.org/path', 'Public'),
    ('found', 'https://127.0.0.1/', 'Public'),
    ('found', 'https://example.org/?token=abc', 'Public'),
])
async def test_inferred_and_unsafe_sources_link_to_provider(store, respond, provenance, uri, label):
    data = {**VALID, 'provenance': provenance, 'sources': [{'uri': uri}]}
    respond(httpx.Response(200, json={'data': data}))
    assert await hunter.find(store, KEY, PERSON) == {
        'address': 'jo@example.com', 'source_url': 'https://hunter.io/email-finder',
        'quote': 'Hunter · ' + label,
    }


@pytest.mark.parametrize('status,code', [
    (401, 'auth'), (403, 'rate'), (429, 'quota'), (451, 'opt_out'), (503, 'temporary'),
    (302, 'temporary'), (200, 'temporary'),
])
async def test_errors_are_sanitized_with_no_redirect_or_retry(store, respond, caplog, status, code):
    caplog.set_level(logging.INFO)
    calls = respond(httpx.Response(status, text=KEY, headers={'Location': 'https://other.org/'}))
    with pytest.raises(hunter.HunterError) as error:
        await hunter.find(store, KEY, PERSON)
    assert [c.url.path for c in calls] == ['/v2/account', '/v2/email-finder']
    assert error.value.code == code
    assert KEY not in str(error.value) + caplog.text
    assert 'Doe' not in caplog.text


async def test_transport_failure_does_not_leak_key_or_response(store, respond):
    respond(None, status=httpx.ReadTimeout(KEY))
    with pytest.raises(hunter.HunterError) as error:
        await hunter.validate(KEY)
    assert error.value.code == 'temporary'
    assert KEY not in str(error.value) and error.value.__context__ is None


async def test_no_match_and_incomplete_contact(store, respond):
    calls = respond(httpx.Response(200, json={'data': None}))
    assert await hunter.find(store, KEY, PERSON) is None
    assert await hunter.find(store, KEY, {**PERSON, 'name': 'Jo'}) is None
    assert await hunter.find(store, KEY, {**PERSON, 'company': ''}) is None
    assert [c.url.path for c in calls] == ['/v2/account', '/v2/email-finder']


@pytest.mark.parametrize('status,code', [
    (account(plan='Starter'), 'plan'), (account(size=51), 'plan'),
    (account(0), 'quota'), (account(0.5), 'quota'), (account(0, kind='searches'), 'quota'),
    (account(days=-1), 'temporary'), (account(days=90), 'temporary'),
    ({**account(), 'reset_date':'invalid'}, 'temporary'),
    ({**account(), 'requests':{}}, 'temporary'),
    ({**account(kind='searches'), 'requests':{'credits':None, **account(kind='searches')['requests']}}, 'temporary'),
    ({**account(), 'requests':{'credits':{'available':50,'used':49,'remaining':12}}}, 'temporary'),
    ({**account(), 'requests':{'credits':{'available':50,'used':49,'remaining':True}}}, 'temporary'),
    (httpx.ReadTimeout('private'), 'temporary'),
])
async def test_never_look_up_without_verified_free_capacity(store, respond, status, code):
    calls = respond(None, status=status)
    with pytest.raises(hunter.HunterError) as error:
        await hunter.find(store, KEY, PERSON)
    assert error.value.code == code
    assert [c.url.path for c in calls] == ['/v2/account']


async def test_paid_plan_cannot_be_connected(respond):
    respond(None, status=account(plan='Growth'))
    with pytest.raises(hunter.HunterError, match='plan'):
        await hunter.validate(KEY)


async def test_confirmed_miss_releases_credit_but_timeout_counts_across_restarts(store, respond):
    status = account(1, kind='searches')
    respond(httpx.Response(200, json={'data':None}), status=status)
    assert await hunter.find(store, KEY, PERSON) is None
    respond(httpx.ReadTimeout('uncertain'), status=status)
    with pytest.raises(hunter.HunterError, match='temporary'):
        await hunter.find(store, KEY, PERSON)
    store.secret('hunter_key', delete=True)
    reopened = Store(store.root)
    reopened.secret('hunter_key', KEY)
    calls = respond(None, status=account(50, days=20))
    with pytest.raises(hunter.HunterError, match='quota'):
        await hunter.find(reopened, KEY, PERSON)
    assert [c.url.path for c in calls] == ['/v2/account']


async def test_external_usage_and_new_billing_period(store, respond):
    respond(httpx.Response(200, json={'data': VALID}))
    assert await hunter.find(store, KEY, PERSON)
    respond(httpx.Response(200, json={'data': VALID}), status=account(1.5))
    assert await hunter.find(store, KEY, PERSON)
    assert store.get('hunter_allowance')['remaining']==0
    store.set('hunter_allowance',{'reset_date':account(days=-1)['reset_date'],'remaining':0})
    respond(httpx.Response(200, json={'data': VALID}))
    assert await hunter.find(store, KEY, PERSON)
    assert store.get('hunter_allowance')['remaining']==49


async def test_disconnect_during_preflight(store, monkeypatch):
    async def get(key, endpoint, params=None):
        assert endpoint=='account'
        store.secret('hunter_key', delete=True)
        return account()
    monkeypatch.setattr(hunter, '_get', get)
    with pytest.raises(hunter.HunterError, match='auth'):
        await hunter.find(store, KEY, PERSON)


async def test_stale_balance_never_issues_two_requests_for_one_credit(store, monkeypatch):
    endpoints = []
    async def get(key, endpoint, params=None):
        endpoints.append(endpoint)
        return account(1) if endpoint=='account' else VALID
    monkeypatch.setattr(hunter, '_get', get)
    def attempt(_):
        try:
            return asyncio.run(hunter.find(store, KEY, PERSON))
        except hunter.HunterError as exc:
            return exc.code
    with ThreadPoolExecutor(max_workers=4) as pool:
        outcomes=list(pool.map(attempt, range(6)))
    assert outcomes.count('quota')==5 and endpoints.count('email-finder')==1


async def test_fifty_stale_credits_are_shared_across_replacement_keys(store, monkeypatch):
    calls = 0

    async def get(key, endpoint, params=None):
        nonlocal calls
        if endpoint == 'account':
            return account(days=10 if key==KEY else 12)
        calls += 1
        return VALID

    monkeypatch.setattr(hunter, '_get', get)
    for _ in range(49):
        assert await hunter.find(store, KEY, PERSON)
    store.secret('hunter_key', 'replacement')
    assert await hunter.find(store, 'replacement', PERSON)
    with pytest.raises(hunter.HunterError, match='quota'):
        await hunter.find(store, 'replacement', PERSON)
    assert calls == 50

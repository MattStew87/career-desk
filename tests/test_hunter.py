import logging

import httpx
import pytest

from app import hunter

pytestmark = pytest.mark.asyncio
PERSON = {'name': 'Jo Doe', 'company': 'Example Inc.', 'notes': 'Private notes'}
KEY = 'test-only'
VALID = {
    'first_name': 'Jo', 'last_name': 'Doe', 'company': 'Example',
    'email': 'jo@example.com', 'domain': 'example.com', 'verification': {'status': 'valid'},
    'provenance': 'found', 'sources': [{'uri': 'https://example.com/people/jo', 'still_on_page': True}],
}


@pytest.fixture
def respond(monkeypatch):
    def setup(response):
        calls = []

        def send(request):
            calls.append(request)
            assert request.method == 'GET'
            assert request.headers['X-API-KEY'] == KEY
            assert KEY not in str(request.url)
            if isinstance(response, Exception):
                raise response
            return response

        monkeypatch.setattr(httpx, 'AsyncHTTPTransport', lambda: httpx.MockTransport(send))
        return calls

    return setup


async def test_account_validation_uses_only_free_endpoint(respond):
    calls = respond(httpx.Response(200, json={'data': {'requests': {}}}))
    assert await hunter.validate(KEY) is None
    assert [str(c.url) for c in calls] == ['https://api.hunter.io/v2/account']


async def test_lookup_sends_minimum_fields_and_does_not_log_contacts(respond, caplog):
    caplog.set_level(logging.INFO)
    calls = respond(httpx.Response(200, json={'data': VALID}))
    result = await hunter.find(KEY, PERSON)
    assert result == {'address': 'jo@example.com', 'source_url': 'https://example.com/people/jo',
                      'quote': 'Hunter · Public'}
    assert len(calls) == 1
    url = calls[0].url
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
async def test_uncertain_or_mismatched_result_is_omitted(respond, change):
    respond(httpx.Response(200, json={'data': {**VALID, **change}}))
    assert await hunter.find(KEY, PERSON) is None


@pytest.mark.parametrize('provenance,uri,label', [
    ('inferred', 'https://example.org/article', 'Inferred'),
    ('found', 'javascript:alert(0)', 'Public'),
    ('found', 'https://example.com@other.org/path', 'Public'),
    ('found', 'https://127.0.0.1/', 'Public'),
    ('found', 'https://example.org/?token=abc', 'Public'),
])
async def test_inferred_and_unsafe_sources_link_to_provider(respond, provenance, uri, label):
    data = {**VALID, 'provenance': provenance, 'sources': [{'uri': uri}]}
    respond(httpx.Response(200, json={'data': data}))
    assert await hunter.find(KEY, PERSON) == {
        'address': 'jo@example.com', 'source_url': 'https://hunter.io/email-finder',
        'quote': 'Hunter · ' + label,
    }


@pytest.mark.parametrize('status,code', [
    (401, 'auth'), (403, 'rate'), (429, 'quota'), (451, 'opt_out'), (503, 'temporary'),
    (302, 'temporary'), (200, 'temporary'),
])
async def test_errors_are_sanitized_with_no_redirect_or_retry(respond, caplog, status, code):
    caplog.set_level(logging.INFO)
    calls = respond(httpx.Response(status, text=KEY, headers={'Location': 'https://other.org/'}))
    with pytest.raises(hunter.HunterError) as error:
        await hunter.find(KEY, PERSON)
    assert len(calls) == 1
    assert error.value.code == code
    assert KEY not in str(error.value) + caplog.text
    assert 'Doe' not in caplog.text


async def test_transport_failure_does_not_leak_key_or_response(respond):
    respond(httpx.ReadTimeout(KEY))
    with pytest.raises(hunter.HunterError) as error:
        await hunter.validate(KEY)
    assert error.value.code == 'temporary'
    assert KEY not in str(error.value) and error.value.__context__ is None


async def test_no_match_and_incomplete_contact(respond):
    calls = respond(httpx.Response(200, json={'data': None}))
    assert await hunter.find(KEY, PERSON) is None
    assert await hunter.find(KEY, {**PERSON, 'name': 'Jo'}) is None
    assert await hunter.find(KEY, {**PERSON, 'company': ''}) is None
    assert len(calls) == 1

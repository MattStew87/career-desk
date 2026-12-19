"""Bounded, read-only Hunter v2 checks. Only return matched professional addresses."""
import asyncio
import json
import math
import re
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit

import httpx

from .store import dump, uid

FINDER = 'https://hunter.io/email-finder'
DOMAIN = re.compile(r'(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}')
ERRORS = {401: 'auth', 403: 'rate', 429: 'quota', 451: 'opt_out'}


class HunterError(Exception):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


async def _get(key, endpoint, params=None):
    if not key.isascii() or not key.isprintable() or not key.strip():
        raise HunterError('auth')
    try:
        request = httpx.Request('GET', 'https://api.hunter.io/v2/' + endpoint,
                                params=params, headers={'X-API-KEY': key, 'Accept': 'application/json'})
        # The transport skips AsyncClient's INFO log of the full contact query and never follows redirects.
        async with asyncio.timeout(10), httpx.AsyncHTTPTransport() as transport:
            response = await transport.handle_async_request(request)
            try:
                if endpoint == 'email-finder' and response.status_code in (400, 404):
                    return None
                if response.status_code != 200:
                    raise HunterError(ERRORS.get(response.status_code, 'temporary'))
                await response.aread()
                body = response.json()
                if isinstance(body, dict) and 'data' in body:
                    return body['data']
            finally:
                await response.aclose()
    except (httpx.HTTPError, TimeoutError, ValueError, OSError):
        pass
    raise HunterError('temporary')


def _allowance(data):
    if not isinstance(data, dict) or not isinstance(data.get('requests'), dict):
        raise HunterError('temporary')
    if data.get('plan_name') != 'Free':
        raise HunterError('plan')
    requests = data['requests']
    pool = requests.get('credits', requests.get('searches'))
    if not isinstance(pool, dict):
        raise HunterError('temporary')
    used, size, left = (pool.get(k) for k in ('used', 'available', 'remaining'))
    if not all(type(n) in (int, float) and 0 <= n < math.inf for n in (used, size, left)):
        raise HunterError('temporary')
    if size > 50 or pool.get('over_quota'):
        raise HunterError('plan')
    if used > 50 or left > 50 or not math.isclose(used + left, size):
        raise HunterError('temporary')
    try:
        reset = datetime.strptime(data.get('reset_date'), '%Y-%m-%d').date()
    except (TypeError, ValueError):
        raise HunterError('temporary') from None
    today = datetime.now(UTC).date()
    if not today < reset <= today + timedelta(days=32):
        raise HunterError('temporary')
    return reset.isoformat(), int(left)


async def validate(key: str) -> None:
    _allowance(await _get(key, 'account'))


def _reserve(store, key, account):
    reset, left = _allowance(account)
    with store.connect(True) as db:
        if key != store.secret('hunter_key'):
            raise HunterError('auth')
        row = db.execute("SELECT value FROM setting WHERE key='hunter_allowance'").fetchone()
        # Avoid reopening a live period on a key change or delayed account response.
        if row:
            prior = json.loads(row[0])
            if prior['reset_date'] > datetime.now(UTC).date().isoformat():
                reset = max(reset, prior['reset_date'])
                left = min(left, prior['remaining'])
        if left < 1:
            raise HunterError('quota')
        reservation = dump({'reset_date': reset, 'remaining': left - 1, 'id': uid()})
        db.execute("INSERT OR REPLACE INTO setting VALUES('hunter_allowance',?)", (reservation,))
    return reservation


def _company(name):
    return re.sub(r'[, ]+(?:inc|corp|ltd|llc)\.?$', '', name.strip().casefold())


def _source(data, key):
    sources = data.get('sources')
    if not isinstance(sources, list):
        return FINDER
    for item in sources:
        if not isinstance(item, dict) or item.get('still_on_page') is False:
            continue
        url = item.get('uri')
        if not isinstance(url, str) or key in url or not url.isprintable():
            continue
        try:
            parts = urlsplit(url)
        except ValueError:
            continue
        if (parts.scheme == 'https' and DOMAIN.fullmatch(parts.netloc.lower())
                and not parts.query and not parts.fragment
                and not parts.netloc.lower().endswith(('.local', '.internal', '.localhost'))):
            return url
    return FINDER


async def find(store, key: str, person: dict) -> dict | None:
    from .contact_email import EMAIL, GENERIC, PERSONAL

    name = ' '.join((person.get('name') or '').split())
    company = (person.get('company') or '').strip()
    if len(name.split()) < 2 or not company:
        return None
    if key != store.secret('hunter_key'):
        raise HunterError('auth')
    reservation = _reserve(store, key, await _get(key, 'account'))
    data = await _get(key, 'email-finder', {'full_name': name, 'company': company,
                                            'verification_status': 'valid', 'max_duration': 6})
    if data is None or (isinstance(data, dict) and 'email' in data and data['email'] is None):
        # A documented miss is free. Never refund across a concurrent reservation or timeout.
        store.execute("""UPDATE setting SET value=json_set(value,'$.remaining',json_extract(value,'$.remaining')+1)
                         WHERE key='hunter_allowance' AND value=?""", (reservation,))
        return None
    if not isinstance(data, dict):
        raise HunterError('temporary')
    if key != store.secret('hunter_key'):
        raise HunterError('auth')
    verification = data.get('verification')
    if not isinstance(verification, dict) or verification.get('status') != 'valid' or data.get('accept_all'):
        return None
    if not all(isinstance(data.get(k), str) and data[k].strip()
               for k in ('first_name', 'last_name', 'company', 'email', 'domain')):
        return None
    reported_name = ' '.join((data['first_name'] + ' ' + data['last_name']).split())
    if reported_name.casefold() != name.casefold() or _company(data['company']) != _company(company):
        return None
    address = data['email'].lower()
    if not EMAIL.fullmatch(address):
        return None
    local, domain = address.split('@')
    if (domain != data['domain'].lower() or not DOMAIN.fullmatch(domain) or domain in PERSONAL
            or local.split('+')[0] in GENERIC or local.startswith('.') or local.endswith('.') or '..' in local):
        return None
    if data.get('provenance') == 'found':
        return {'address': address, 'source_url': _source(data, key), 'quote': 'Hunter · Public'}
    if data.get('provenance') == 'inferred':
        return {'address': address, 'source_url': FINDER, 'quote': 'Hunter · Inferred'}
    return None

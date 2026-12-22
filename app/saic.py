"""Read SAIC's public Oracle careers feed, used by its own applicant website."""
from __future__ import annotations

import asyncio
import re
from urllib.parse import urlencode, urlsplit

import httpx

from .net import fetch, plain

HOST = 'eihu.fa.us8.oraclecloud.com'
BOARD = f'https://{HOST}/hcmUI/CandidateExperience/en/sites/CX'
API = f'https://{HOST}/hcmRestApi/resources/latest/'
NUMBER = re.compile(r'(?:T)?[0-9]+')
LABEL = re.compile(r'\b(?:job\s*id|req(?:uisition)?(?:\s*(?:id|number|no\.?))?)\s*[:#-]?\s*(T?[0-9]{6,9})\b', re.I)
DETAIL_LIMIT = 40


def is_board(url):
    p = urlsplit(url)
    return (p.hostname == 'jobs.saic.com' and p.path.rstrip('/') == '/search/jobs'
            or p.hostname == HOST and re.fullmatch(r'/hcmUI/CandidateExperience/en/sites/CX(?:_1)?(?:/jobs)?/?', p.path) is not None)


def job_number(url):
    p = urlsplit(url or '')
    if p.hostname != HOST:
        return None
    match = re.fullmatch(r'/hcmUI/CandidateExperience/en/sites/CX(?:_1)?/job/(T?[0-9]+)(?:/apply)?/?', p.path)
    return match[1] if match else None


def is_posting(url):
    # jobs.saic.com uses a separate listing ID in the slug, distinct from the requisition.
    p = urlsplit(url or '')
    return job_number(url) is not None or (
        p.hostname == 'jobs.saic.com' and re.fullmatch(r'/jobs/\d+(?:-[^/]+)?/?', p.path) is not None)


def key(number):
    return f'oracle:{HOST}:{number}'


def requisition(job):
    """Resolve an identified SAIC job, including older copies from other boards."""
    for field in ('url', 'apply_url'):
        if number := job_number(job.get(field)):
            return number
    prefix, _, number = (job.get('external_key') or '').rpartition(':')
    if prefix == f'oracle:{HOST}' and NUMBER.fullmatch(number):
        return number
    for field in ('description', 'title'):
        if match := LABEL.search(job.get(field) or ''):
            return match[1].upper()
    return None


async def request(endpoint, **params):
    url = API + endpoint + '?' + urlencode({'onlyData': 'true', **params})
    try:
        response = await fetch(url, max_bytes=16_000_000)
    except (httpx.TransportError, httpx.HTTPStatusError) as exc:
        if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code not in (500, 502, 503, 504):
            raise
        await asyncio.sleep(1)
        response = await fetch(url, max_bytes=16_000_000)
    return response.json()


def posting(row):
    number = str(row['Id'])
    # Some postings put the entire public job description under qualifications.
    sections = [row.get('ExternalDescriptionStr') or row.get('ShortDescriptionStr'),
                row.get('ExternalResponsibilitiesStr'), row.get('ExternalQualificationsStr')]
    description = '\n\n'.join(dict.fromkeys(plain(section) for section in sections if section)).strip()
    if not NUMBER.fullmatch(number) or not row.get('Title') or not description:
        raise ValueError(f'SAIC returned an incomplete posting for {number}')
    locations = [row.get('WorkplaceType'), row.get('PrimaryLocation')]
    locations.extend(item.get('Name') for item in row.get('secondaryLocations') or [])
    description += '\n' + '\n'.join(f"{item['Prompt']}: {item['Value']}"
        for item in row.get('requisitionFlexFields') or [] if item.get('Prompt') and item.get('Value'))
    url = f'{BOARD}/job/{number}'
    return {'title': row['Title'], 'company': 'SAIC', 'description': description.strip(),
            'location': ' · '.join(dict.fromkeys(x for x in locations if x)),
            'url': url, 'apply_url': url, 'external_key': key(number),
            'posted_at': row.get('ExternalPostedStartDate'), 'source': 'careers:' + BOARD}


async def details(numbers, *, retry_missing=True):
    # Oracle's public ById finder accepts the same requisition-number OR list used by its UI.
    if not numbers or any(not NUMBER.fullmatch(n) for n in numbers):
        raise ValueError('Invalid SAIC requisition number')
    data = await request('recruitingCEJobRequisitionDetails', expand='all',
                         finder='ById;Id=' + ' or '.join(numbers) + ',siteNumber=CX')
    rows = data.get('items')
    if not isinstance(rows, list) or data.get('hasMore'):
        raise ValueError('SAIC returned a truncated detail response')
    found = {str(r.get('Id')) for r in rows}
    if len(rows) != len(found) or found.difference(numbers):
        raise ValueError('SAIC returned duplicate or unexpected requisitions')
    missing = [n for n in numbers if n not in found]
    if missing and not retry_missing:
        raise ValueError(f"SAIC no longer returned details for {', '.join(missing)}")
    jobs = await asyncio.to_thread(list, map(posting, rows))
    if missing:
        jobs.extend(await details(missing, retry_missing=False))
    return jobs


class ListingChanged(ValueError):
    pass


async def listing_numbers():
    numbers = []
    seen = set()
    offset = 0
    expected = None
    for _ in range(25):  # Bounded, but never silently report a partial board as complete.
        data = await request('recruitingCEJobRequisitions', expand='requisitionList.secondaryLocations',
            finder=f'findReqs;siteNumber=CX,facetsList=NONE,limit=200,offset={offset},sortBy=POSTING_DATES_DESC')
        items = data.get('items')
        if not isinstance(items, list) or len(items) != 1:
            raise ValueError('SAIC returned an invalid job listing')
        page = items[0]
        rows, total = page.get('requisitionList'), page.get('TotalJobsCount')
        if not isinstance(rows, list) or not rows or not isinstance(total, int) or page.get('Offset') != offset:
            raise ValueError('SAIC returned invalid pagination')
        if expected is None:
            expected = total
        if total != expected:
            raise ListingChanged('SAIC posting count changed during pagination')
        if offset + len(rows) > expected:
            raise ValueError('SAIC returned more postings than its total')
        ids = [str(row.get('Id', '')) for row in rows]
        if any(not NUMBER.fullmatch(n) for n in ids) or len(set(ids)) != len(ids) or seen.intersection(ids):
            raise ValueError('SAIC pagination repeated or returned invalid jobs')
        numbers.extend(ids)
        seen.update(ids)
        offset += len(rows)
        if offset == total:
            break
    else:
        raise ValueError('SAIC exceeded the bounded scan size')
    return numbers


async def fetch_jobs():
    for attempt in range(2):
        try:
            numbers=await listing_numbers()
            break
        except ListingChanged:
            if attempt:raise
    jobs = []
    chunks = [numbers[i:i+DETAIL_LIMIT] for i in range(0, len(numbers), DETAIL_LIMIT)]
    for start in range(0, len(chunks), 4):
        # Finish at most four in-flight requests on failure. Never launch the rest.
        batches = await asyncio.gather(*(details(chunk) for chunk in chunks[start:start+4]),
                                       return_exceptions=True)
        for batch in batches:
            if isinstance(batch, BaseException):
                raise batch
            jobs.extend(batch)
    return jobs

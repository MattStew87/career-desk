"""Read SAIC's public Oracle careers feed, used by its own applicant website."""
from __future__ import annotations

import asyncio
import re
from urllib.parse import urlencode, urlsplit

from .net import fetch, plain

HOST = 'eihu.fa.us8.oraclecloud.com'
BOARD = f'https://{HOST}/hcmUI/CandidateExperience/en/sites/CX'
API = f'https://{HOST}/hcmRestApi/resources/latest/'
NUMBER = re.compile(r'(?:T)?[0-9]+')


def is_board(url):
    p = urlsplit(url)
    return (p.hostname == 'jobs.saic.com' and p.path.rstrip('/') == '/search/jobs'
            or p.hostname == HOST and re.fullmatch(r'/hcmUI/CandidateExperience/en/sites/CX(?:_1)?(?:/jobs)?/?', p.path) is not None)


def job_number(url):
    p = urlsplit(url)
    if p.hostname != HOST:
        return None
    match = re.fullmatch(r'/hcmUI/CandidateExperience/en/sites/CX(?:_1)?/job/(T?[0-9]+)(?:/apply)?/?', p.path)
    return match[1] if match else None


def key(number):
    return f'oracle:{HOST}:{number}'


async def request(endpoint, **params):
    return (await fetch(API + endpoint + '?' + urlencode({'onlyData': 'true', **params}),
                        max_bytes=16_000_000)).json()


def posting(row):
    number = str(row['Id'])
    if not NUMBER.fullmatch(number) or not row.get('Title') or not row.get('ExternalDescriptionStr'):
        raise ValueError('SAIC returned an incomplete posting')
    locations = [row.get('WorkplaceType'), row.get('PrimaryLocation')]
    locations.extend(item.get('Name') for item in row.get('secondaryLocations') or [])
    # Keep the public requirements and clearance fields, not just the summary.
    description = '\n\n'.join(plain(row.get(field) or '') for field in (
        'ExternalDescriptionStr', 'ExternalResponsibilitiesStr', 'ExternalQualificationsStr'))
    description += '\n' + '\n'.join(f"{item['Prompt']}: {item['Value']}"
        for item in row.get('requisitionFlexFields') or [] if item.get('Prompt') and item.get('Value'))
    url = f'{BOARD}/job/{number}'
    return {'title': row['Title'], 'company': 'SAIC', 'description': description.strip(),
            'location': ' · '.join(dict.fromkeys(x for x in locations if x)),
            'url': url, 'apply_url': url, 'external_key': key(number),
            'posted_at': row.get('ExternalPostedStartDate'), 'source': 'careers:' + BOARD}


async def details(numbers):
    # Oracle's public ById finder accepts the same requisition-number OR list used by its UI.
    if not numbers or any(not NUMBER.fullmatch(str(n)) for n in numbers):
        raise ValueError('Invalid SAIC requisition number')
    data = await request('recruitingCEJobRequisitionDetails', expand='all',
                         finder='ById;Id=' + ' or '.join(numbers) + ',siteNumber=CX')
    rows = data.get('items')
    if not isinstance(rows, list) or data.get('hasMore') or {str(r.get('Id')) for r in rows} != set(numbers):
        raise ValueError('SAIC listings changed or returned incomplete details; retry the scan')
    return [posting(row) for row in rows]


async def fetch_jobs():
    numbers = []
    seen = set()
    offset = 0
    for _ in range(25):  # Bounded, but never silently report a partial board as complete.
        data = await request('recruitingCEJobRequisitions', expand='requisitionList.secondaryLocations',
            finder=f'findReqs;siteNumber=CX,facetsList=NONE,limit=200,offset={offset},sortBy=POSTING_DATES_DESC')
        items = data.get('items')
        if not isinstance(items, list) or len(items) != 1:
            raise ValueError('SAIC returned an invalid job listing')
        page = items[0]
        rows, total = page.get('requisitionList'), page.get('TotalJobsCount')
        if not isinstance(rows, list) or not isinstance(total, int) or page.get('Offset') != offset:
            raise ValueError('SAIC returned invalid pagination')
        ids = [str(row.get('Id', '')) for row in rows]
        if any(not NUMBER.fullmatch(n) for n in ids) or len(set(ids)) != len(ids) or seen.intersection(ids):
            raise ValueError('SAIC pagination repeated or returned invalid jobs')
        numbers.extend(ids)
        seen.update(ids)
        offset += len(rows)
        if offset >= total:
            break
        if not rows:
            raise ValueError('SAIC returned an incomplete job listing')
    else:
        raise ValueError('SAIC exceeded the bounded scan size')
    semaphore = asyncio.Semaphore(4)
    async def batch(chunk):
        async with semaphore:
            return await details(chunk)
    batches = await asyncio.gather(*(batch(numbers[i:i+40]) for i in range(0, len(numbers), 40)))
    return [job for batch in batches for job in batch]

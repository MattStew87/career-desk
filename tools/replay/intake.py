"""Replay synthetic publisher and alert inputs against the live intake code.

The labels describe observable fields. A native job page is an application
route when it exposes Apply. A listing with no evidenced route is unknown.
Rows sharing a family are related variants, not independent samples.
"""
import json
from datetime import datetime, timezone
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.sax.saxutils import escape

import httpx

from app import discovery, job_import, sessions
from app.sessions.schema import activate
from app.store import Store
from tools.isolated import require_isolation
from tools.replay.intake_fixtures import DUPLICATE_CASES, ROLES

FIELDS = ('title', 'company', 'location', 'posted_at', 'apply_url')
DATE = '2026-10-13T14:00:00+00:00'
EXTRACTION_FAMILIES = {
    'development': (
        'greenhouse-publication-over-edit', 'lever-published-milliseconds', 'ashby-explicit-hybrid',
        'rss-item-publication', 'remotive-explicit-candidate-region', 'jsonld-graph-and-markup',
        'jsonld-explicit-apply-link', 'linkedin-alert-badges-and-pay', 'indeed-click-route',
    ),
    'validation': (
        'greenhouse-alternate-publication', 'lever-europe-rfc-date', 'ashby-secondary-offices',
        'rss-channel-date-only', 'remotive-country-unknown', 'jsonld-same-title-sibling',
        'jsonld-unpublished-apply-link', 'linkedin-page-location-conflict', 'handshake-unpublished',
    ),
    'heldout': (
        'greenhouse-edited-no-publication', 'lever-created-no-publication', 'ashby-remote-flag-only',
        'rss-no-publisher-or-date', 'remotive-first-seen-only', 'jsonld-requisition-conflict',
        'jsonld-no-evidenced-apply-route', 'linkedin-no-matching-alert-location', 'wellfound-native-route',
    ),
}


def _description(role):
    return (
        f'Join {role.company} to {role.work}. The delivery team owns implementation, '
        'testing and incident follow-up. Document failure modes and define service '
        'metrics with partner teams. Candidates should have experience debugging '
        'production services and reviewing changes with operations staff.'
    )


def _url(platform, role, number):
    if platform.startswith('linkedin'):
        parts = 'comm/jobs/view/fixture-opening-' if platform.endswith('_alias') else 'jobs/view/'
        return f'https://www.linkedin.com/{parts}{number}/?tracking=digest'
    if platform.startswith('indeed'):
        parts = 'rc/clk' if platform.endswith('_alias') else 'viewjob'
        return f'https://www.indeed.com/{parts}?jk={number:016x}&utm_source=digest'
    if platform.startswith('greenhouse'):
        host = 'boards.greenhouse.io' if platform.endswith('_alias') else 'job-boards.greenhouse.io'
        return f'https://{host}/{role.slug}/jobs/{number}'
    if platform.startswith('ashby'):
        suffix = '/application' if platform.endswith('_alias') else ''
        return f'https://jobs.ashbyhq.com/{role.slug}/00000000-0000-4000-8000-{number:012d}{suffix}'
    if platform.startswith('lever'):
        host = 'jobs.eu.lever.co' if platform.startswith('lever_eu') else 'jobs.lever.co'
        suffix = '/apply' if platform.endswith('_alias') else ''
        return f'https://{host}/{role.slug}/00000000-0000-4000-8000-{number:012d}{suffix}'
    if platform == 'handshake':
        return f'https://app.joinhandshake.com/stu/jobs/{number}'
    if platform == 'wellfound':
        return f'https://wellfound.com/jobs/{number}-fixture-opening'
    base = f'https://{role.slug}.example.test/jobs/{number}'
    return base + '/?utm_campaign=newsletter#role' if platform == 'employer_alias' else base


def _expected(role, **changes):
    return dict(title=role.title, company=role.company, location=role.location,
                posted_at=None, apply_url=None) | changes


def _one_feed(kind, role, response):
    rows = discovery._parse_feed({'kind': kind, 'locator': role.slug, 'name': role.company}, response)
    if len(rows) != 1:
        raise ValueError(f'Expected one listing in the fixture, received {len(rows)}')
    return rows[0]


def _feed(platform, role, number, split):
    description = _description(role)
    url = _url(platform, role, number)
    title = role.title
    location = role.location
    expected = _expected(role, apply_url=url, posted_at=DATE)
    if platform == 'greenhouse':
        row = dict(id=number, title=title, absolute_url=url, content=description,
                   location={'name': location}, requisition_id=f'ENG-{number}',
                   updated_at='2026-10-20T12:00:00Z')
        if split == 'development':
            row.update(first_published=DATE, published_at='2026-10-17T14:00:00Z')
        elif split == 'validation':
            row['published_at'] = DATE
        else:
            expected['posted_at'] = None
        expected['apply_url'] = f'https://job-boards.greenhouse.io/embed/job_app?for={role.slug}&token={number}'
        response = httpx.Response(200, json={'jobs': [row]})
    elif platform.startswith('lever'):
        row = dict(id=f'{number:012d}', text=title, categories={'location': location},
                   descriptionPlain=description, hostedUrl=url, applyUrl=url + '/apply',
                   workplaceType='hybrid', createdAt='2026-10-04T08:00:00Z')
        if split == 'development':
            row['publishedAt'] = 1791900000000
        elif split == 'validation':
            row['postedAt'] = 'Tue, 13 Oct 2026 14:00:00 GMT'
        else:
            expected['posted_at'] = None
        expected.update(location=f'{location} hybrid', apply_url=url + '/apply')
        response = httpx.Response(200, json=[row])
    elif platform == 'ashby':
        row = dict(title=title, location=location, jobUrl=url, applyUrl=url + '/application',
                   descriptionPlain=description, isListed=True, isRemote=True, publishedAt=DATE)
        expected['apply_url'] = url + '/application'
        if split == 'development':
            row['workplaceType'] = 'Hybrid'
            expected['location'] = f'Hybrid · {location}'
        elif split == 'validation':
            row.update(workplaceType='OnSite', isRemote=False,
                       secondaryLocations=[{'location': 'Providence, RI', 'address': {'addressCountry': 'US'}}])
            expected['location'] = f'On-site · {location} · Providence, RI · US'
        else:
            # A bare isRemote flag supports remote or hybrid, without resolving which.
            expected['location'] = f'Remote or hybrid · {location}'
        response = httpx.Response(200, json={'jobs': [row]})
    elif platform == 'remotive':
        region = 'United States' if split != 'validation' else ''
        row = dict(id=number, title=title, url=url, company_name=role.company,
                   description=description, candidate_required_location=region)
        expected['location'] = 'Remote · United States' if region else 'Remote'
        if split == 'heldout':
            row['first_seen'] = '2026-10-21T10:15:00Z'
            expected['posted_at'] = None
        else:
            row['publication_date'] = DATE
        response = httpx.Response(200, json={'jobs': [row]})
    else:
        description = description.replace(role.company, 'our organization')
        publication = '<pubDate>Tue, 13 Oct 2026 14:00:00 GMT</pubDate>' if split == 'development' else ''
        channel = '<lastBuildDate>Wed, 21 Oct 2026 14:00:00 GMT</lastBuildDate>' if split == 'validation' else ''
        response = httpx.Response(200, text=(
            f'<rss version="2.0"><channel><title>Regional engineering roles</title>{channel}<item>'
            f'<title>{escape(title)}</title><link>{escape(url)}</link><description>'
            f'{escape(description)}</description>{publication}</item></channel></rss>'
        ))
        expected.update(company=None, location=None, posted_at=DATE if publication else None)
    return expected, partial(_one_feed, platform, role, response)


def _structured(role, number, split, *, link_case):
    url = _url('employer', role, number)
    app_url = url + '/apply'
    req = f'ENG-{number}'
    job = {
        '@context': 'https://schema.org',
        '@type': 'JobPosting',
        'identifier': {'value': req},
        'title': role.title,
        'description': f'<p>{_description(role)}</p>',
        'hiringOrganization': {'name': role.company},
        'jobLocation': {'address': role.location},
        'url': url,
        'datePosted': DATE,
    }
    organization = {'@type': 'Organization', 'name': 'Fixture hosting vendor'}
    related = job | {
        'identifier': {'value': f'ENG-{number + 1}'},
        'url': url + '-related',
        'jobLocation': {'address': 'Calgary, AB'},
        'datePosted': '2026-09-24',
    }
    evidence = '<a href="' + app_url + '">Apply to ' + req + '</a>'
    expected = _expected(role, posted_at=DATE, apply_url=app_url)
    if link_case:
        nodes = job
        if split != 'development':
            del job['datePosted']
            job['dateModified'] = '2026-10-21T10:00:00Z'
            evidence = f'<a href="/jobs/{number}/apply">Apply to {req}</a>'
            expected['posted_at'] = None
        if split == 'heldout':
            evidence = '<a href="/careers">Visit our careers page</a>'
            expected['apply_url'] = None
    elif split == 'development':
        nodes = {'@graph': [organization, job]}
        evidence = '<a href="' + url + '">Apply to ' + req + '</a>'
        expected['apply_url'] = url
    elif split == 'validation':
        nodes = [job, related, organization]
    else:
        nodes = {'@graph': [organization, job, related]}
        # The visible primary requisition and job URL distinguish the sibling with the same title.
        evidence += '<aside>Related opening: ' + related['identifier']['value'] + '</aside>'
    html = (
        '<script type="application/ld+json">{incomplete</script>'
        f'<script type="application/ld+json">{json.dumps(nodes)}</script>'
        f'<h1>{escape(role.title)}</h1><main><p>Requisition {req}</p>{evidence}</main>'
    )
    return expected, partial(discovery.parse_job_page, url, html)


def _linkedin(role, number, split, variant):
    final_url = f'https://www.linkedin.com/jobs/view/{number}'
    source = final_url + '/?tracking=alert-' + str(number)
    page = {
        'url': final_url,
        'job_data': {'title': role.title, 'description': _description(role), 'buttons': ['Easy Apply']},
    }

    def card(company, location, target, extra=''):
        return f'{role.title}\n{company}\n{location}\n{extra}View job: {target}\n------\n'

    before = card('Fictional Neighbour Systems', 'Calgary, AB', _url('linkedin', role, number - 1))
    after = card(role.company, 'Denver, CO', _url('linkedin', role, number + 1))
    if split == 'development':
        extra = ('Actively recruiting\n$110,000/yr - $139,000/yr\n', 'Promoted\n', 'Easy Apply\n', '')[variant]
        exact = card(role.company, role.location, source, extra)
        expected = _expected(role, apply_url=final_url)
    elif split == 'validation':
        exact = card(role.company, 'Philadelphia, PA', source)
        page['job_data'].update(company=role.company, location=role.location)
        expected = _expected(role, apply_url=final_url)
    else:
        # A matching title in another card never proves location for the requested job.
        exact = f'{role.title}\n{role.company}\nView job: {source}\n------\n'
        page['job_data']['company'] = role.company
        expected = _expected(role, location=None, apply_url=final_url)
    message = {'sender': 'LinkedIn <jobs-noreply@linkedin.com>',
               'body': 'Your job alert\n\n' + before + exact + after,
               'received_at': 1792492800.0}
    return expected, partial(_browser, page, message=message, source=source)


def _browser(page, **kwargs):
    posting, _ = job_import.browser_posting(page, **kwargs)
    return posting


def _other_board(platform, role, number):
    url = _url(platform, role, number)
    if platform == 'indeed':
        url = f'https://www.indeed.com/viewjob?jk={number:016x}'
    encoded_url = _url('indeed_alias', role, number) if platform == 'indeed' else url
    data = {'title': role.title, 'company': role.company, 'location': role.location,
            'description': _description(role), 'buttons': ['Apply']}
    page = {'url': encoded_url, 'job_data': data, 'status': 200}
    return _expected(role, apply_url=url), partial(_browser, page)


def _comparable(job):
    result = {key: (job.get(key) or '').strip() or None for key in FIELDS}
    if result['location']:
        result['location'] = result['location'].strip(' ·') or None
    if result['posted_at']:
        try:
            date = datetime.fromisoformat(result['posted_at'])
        except ValueError:
            return result
        result['posted_at'] = date.astimezone(timezone.utc).isoformat() if date.tzinfo else date.isoformat()
    return result


def extraction(split: str) -> list[dict]:
    """Return field observations with errors retained as individual rows."""
    require_isolation()
    families = EXTRACTION_FAMILIES[split]
    roles = ROLES[split]
    other_board = {'development': 'indeed', 'validation': 'handshake', 'heldout': 'wellfound'}[split]
    platforms = ('greenhouse', 'lever_eu' if split == 'validation' else 'lever', 'ashby',
                 'rss', 'remotive', 'employer', 'employer', 'linkedin', other_board)
    offset = list(ROLES).index(split) * 10_000
    rows = []
    for index, (family, platform) in enumerate(zip(families, platforms, strict=True)):
        for variant in range(4):
            role = roles[(index * 3 + variant) % len(roles)]
            number = 8_714_000_000 + offset + index * 100 + variant * 5
            if index < 5:
                expected, parse = _feed(platform, role, number, split)
            elif platform == 'employer':
                expected, parse = _structured(role, number, split, link_case=index == 6)
            elif platform == 'linkedin':
                expected, parse = _linkedin(role, number, split, variant)
            else:
                expected, parse = _other_board(platform, role, number)
            error = None
            try:
                observed = _comparable(parse())
            except Exception as exc:
                observed = dict.fromkeys(FIELDS)
                error = f'{type(exc).__name__}: {exc}'
            rows.append(dict(id=f'{split}:{family}:{variant + 1}', platform=platform,
                             family=family, expected=expected, observed=observed, error=error))
    return rows


def _pair(role, number, routes, relation):
    left_route, right_route = routes.split('/')
    # The two links encode the same ID only for a fixture with a URL alias.
    other = number if right_route.endswith('_alias') else number + 1
    left_url = _url(left_route, role, number)
    right_url = _url(right_route, role, other)
    base = dict(company=role.company, title=role.title, location=role.location, status='discovered')
    desc = _description(role)
    requisition = f' Engineering requisition ENG-{number}.'
    left = base | dict(url=left_url, apply_url=left_url, source=left_route, description=desc + requisition)
    right = base | dict(url=right_url, apply_url=right_url, source=right_route, description=desc + requisition)
    if relation == 'repost':
        right['description'] = desc
    elif relation == 'shared':
        application = left_url if left_route in ('greenhouse', 'ashby') else _url('lever', role, number + 12)
        left['apply_url'] = right['apply_url'] = application
    elif relation == 'shared_generic':
        left['apply_url'] = right['apply_url'] = f'https://{role.slug}.example.test/apply'
        right['description'] = desc + f' Engineering requisition ENG-{other}.'
    elif relation in ('format', 'limited_name'):
        suffix = ' Ltd.' if relation == 'limited_name' else ', Inc.'
        right.update(company=role.company.upper() + suffix, title=role.title.replace(',', ' –').lower())
        left['description'] = right['description'] = desc
    elif relation == 'edited':
        right['description'] += ' Work with the release team to schedule changes to production.'
    elif relation == 'requisition':
        right['description'] = desc + f' Engineering requisition ENG-{other}.'
    elif relation == 'subsidiary':
        right['company'] = role.company + ' Europe'
    elif relation == 'same_req_other_employer':
        right['company'] = 'Marsh Kite Consulting'
    elif relation == 'different_client':
        left['company'] = role.company + ' Services'
        right.update(company='Brass Junction Staffing', description=desc + f' Client requisition CLIENT-{other}.')
    elif relation == 'location':
        left['location'] += ' (five days on site)'
        right['location'] = 'Seattle, WA (five days on site)'
        left['description'] = right['description'] = desc
    elif relation == 'missing_location':
        right['location'] = ''
        left['description'] = right['description'] = desc
    elif relation == 'abbreviation':
        place, region = role.location.split(', ')
        right['location'] = place + ', ' + {'MA': 'Massachusetts', 'VA': 'Virginia', 'MD': 'Maryland', 'DC': 'District of Columbia'}[region]
        left['description'] = right['description'] = desc
    elif relation in ('remote', 'remote_conflict'):
        left['location'] = 'Remote — United States'
        right['location'] = 'Remote, U.S. (HQ Washington, DC)' if relation == 'remote' else 'Remote — Canada only'
        left['description'] = right['description'] = desc
    elif relation in ('level', 'grade'):
        if relation == 'grade':
            left['title'] = 'Level I ' + role.title
            right['title'] = 'Level III ' + role.title
            right['description'] = desc + ' Own service design reviews and mentor newer engineers.'
        else:
            right['title'] = 'Lead ' + role.title
            right['description'] = desc + ' Lead six engineers and set staffing and delivery priorities.'
        left['description'] = desc
    elif relation == 'department':
        left['description'] = desc
        right['description'] = (
            f'Join {role.company} on the customer identity platform. Build federated '
            'sign-in integrations, own the tenant provisioning API, and keep '
            'audit logs available. Review service contracts with partner teams. '
            'Candidates should have experience debugging production services and '
            'reviewing changes with operations staff.'
        )
    elif relation == 'query_distinct':
        form = f'https://{role.slug}.example.test/submit?jobId='
        left['apply_url'], right['apply_url'] = form + str(number), form + str(other)
        right['description'] = desc + f' Engineering requisition ENG-{other}.'
    elif relation == 'thin':
        left['description'] = right['description'] = 'Join our growing software organization. See our careers site for duties.'
    for posting in (left, right):
        posting['external_key'] = discovery.job_key(posting['url'])
    return left, right


def _suppressed(left, right):
    with TemporaryDirectory(prefix='career-intake-') as folder:
        store = Store(Path(folder))
        activate(store)
        sessions.action(store, 'start', {'id': None})
        first_id, inserted = store.upsert_job(left)
        if not inserted or not store.one('SELECT 1 FROM posting_identity WHERE job_id=?', (first_id,)):
            raise RuntimeError('First listing did not enter the daily search with a persisted identity')
        second_id, inserted = store.upsert_job(right)
        members = store.rows('SELECT job_id FROM batch_item')
        if {row['job_id'] for row in members} != ({first_id, second_id} if inserted else {first_id}):
            raise RuntimeError('Daily search membership did not match the intake decision')
        if inserted == (second_id == first_id) or second_id is None:
            raise RuntimeError('Intake decision did not match the returned posting identity')
        return not inserted


def duplicates(split: str) -> list[dict]:
    """Check whether the second posting is suppressed by real daily intake."""
    require_isolation()
    roles = ROLES[split]
    offset = list(ROLES).index(split) * 10_000
    rows = []
    for index, (family, routes, relation, expected) in enumerate(DUPLICATE_CASES[split]):
        platform = routes.split('/')[1].removesuffix('_alias')
        for variant in range(3):
            role = roles[(index * 2 + variant) % len(roles)]
            number = 8_761_000_000 + offset + index * 100 + variant * 5
            try:
                observed = _suppressed(*_pair(role, number, routes, relation))
                error = None
            except Exception as exc:
                observed = None
                error = f'{type(exc).__name__}: {exc}'
            rows.append(dict(id=f'{split}:{family}:{variant + 1}', platform=platform,
                             family=family, expected=expected, observed=observed, error=error))
    return rows

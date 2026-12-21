"""Offline employer detail pages. Sibling jobs must never supply the selected job's fields."""
import json

import pytest

from app import discovery, regional_boards
from app.job_import import browser_posting


URL = 'https://careers.example.org/positions/741'
DESCRIPTION = 'Build event pipelines for our engineering team. ' * 5
POSTING = {
    '@type': 'JobPosting', 'title': 'Data Engineer', 'description': DESCRIPTION,
    'url': '/positions/741/', 'identifier': {'value': 'DATA-741'},
    'hiringOrganization': {'name': 'Workshop'},
    'jobLocation': {'address': 'Arlington, VA'}, 'datePosted': '2026-11-03',
}
OTHER = POSTING | {
    'url': '/positions/7410', 'identifier': {'value': 'DATA-7410'},
    'jobLocation': {'address': 'Raleigh, NC'}, 'datePosted': '2026-09-05',
    'baseSalary': {'currency': 'USD', 'value': 103000},
}


def detail(nodes, body=''):
    return (
        f'<script type="application/ld+json">{json.dumps(nodes)}</script>'
        f'<h1>Data Engineer</h1><main>{body}<p>{DESCRIPTION}</p></main>'
    )


@pytest.mark.parametrize('nodes', [[POSTING, OTHER], {'@graph': [OTHER, POSTING]}])
def test_tracking_and_script_order_do_not_change_the_opening(nodes):
    url = URL + '?utm_medium=weekly#description'
    job = discovery.parse_job_page(url, detail(nodes))
    assert job['location'] == 'Arlington, VA'
    assert job['posted_at'] == '2026-11-03'
    assert job.get('salary_min') is None
    assert job.get('requisition') == 'DATA-741'
    assert job['url'] == url


def test_builtin_keeps_location_from_the_matching_opening():
    url = 'https://builtin.com/job/workshop/741'
    primary = POSTING | {'url': url, 'jobLocation': {'address': {'addressLocality': 'Arlington'}}}
    sibling = OTHER | {'jobLocation': {'address': {'addressLocality': 'Raleigh'}}}
    job = regional_boards.parse(url, detail({'@graph': [primary, sibling]}))
    assert job['location'] == 'Arlington'


def test_visible_requisition_distinguishes_unlinked_same_title_jobs():
    nodes = [dict(node, url=None) for node in (POSTING, OTHER)]
    html = detail(nodes, '<p>Requisition ID: <b>data-741</b></p><aside>Req #DATA-7410</aside>')
    assert discovery.parse_job_page(URL, html)['location'] == 'Arlington, VA'


def test_visible_title_distinguishes_postings_without_urls():
    nodes = [dict(POSTING, url=None), dict(OTHER, url=None, title='Senior Data Engineer')]
    assert discovery.parse_job_page(URL, detail(nodes))['location'] == 'Arlington, VA'


@pytest.mark.parametrize('nodes', [
    [OTHER],
    [dict(POSTING, url=None), dict(OTHER, url=None)],
    [dict(POSTING, url='?job=741'), dict(OTHER, url='?job=7410')],
])
def test_unknown_opening_keeps_visible_details_without_borrowing_sibling_evidence(nodes):
    job = discovery.parse_job_page(URL, detail(nodes))
    assert job['title'] == 'Data Engineer'
    assert not job.get('location')
    assert not job.get('posted_at')
    assert 'requisition' not in job


@pytest.mark.parametrize('identifier', [True, {}, {'value': ['DATA-741']}, 'Unknown', 'https://example.org/741'])
def test_never_infer_requisition_or_publish_date_from_unrelated_metadata(identifier):
    node = dict(POSTING, identifier=identifier, datePosted=None, dateModified='2026-11-04')
    job = discovery.parse_job_page(URL, detail(node))
    assert 'requisition' not in job
    assert not job.get('posted_at')


def test_malformed_graph_cannot_mask_valid_posting():
    html = detail([POSTING, {'@type': 3}, {'@graph': None}])
    assert discovery.parse_job_page(URL, html)['location'] == 'Arlington, VA'


def test_browser_falls_back_to_visible_board_details_for_foreign_json_ld():
    data = {'title': 'Data Engineer', 'company': 'Visible Employer', 'description': DESCRIPTION,
            'json_ld': [json.dumps(OTHER)]}
    job, _ = browser_posting({'url': 'https://www.linkedin.com/jobs/view/998', 'job_data': data})
    assert job['company'] == 'Visible Employer'
    assert not job.get('location')


def test_conflicting_primary_requisition_prevents_stale_structured_fields():
    html = detail(POSTING, '<p>Job requisition number: DATA-7410</p>')
    job = discovery.parse_job_page(URL, html)
    assert 'requisition' not in job
    assert not job.get('location')


@pytest.mark.parametrize('url', [
    'https://www.linkedin.com/jobs/view/741',
    'https://app.joinhandshake.com/stu/jobs/741',
    'https://wellfound.com/jobs/741-data-engineer',
    'https://builtin.com/job/workshop/741',
])
def test_board_id_does_not_become_an_employer_requisition(url):
    job = discovery.parse_job_page(url, detail(dict(POSTING, url=url, identifier={'value': 741})))
    assert job['location'] == 'Arlington, VA'
    assert 'requisition' not in job


def test_hidden_related_requisition_cannot_steer_selection():
    nodes = [dict(node, url=None) for node in (POSTING, OTHER)]
    html = detail(nodes, '<div hidden>Requisition DATA-7410</div>')
    assert not discovery.parse_job_page(URL, html).get('location')


@pytest.mark.parametrize('url', ['https://remotive.com/jobs/741', 'https://jobs.glassdoor.com/jobs/741'])
def test_shared_aggregator_catalog_prevents_requisition_assignment(url):
    job = discovery.parse_job_page(url, detail(dict(POSTING, url=url)))
    assert 'requisition' not in job


def test_exact_url_cannot_override_the_visible_primary_title():
    job = discovery.parse_job_page(URL, detail(dict(POSTING, title='Sales Engineer')))
    assert job['title'] == 'Data Engineer'
    assert not job.get('location')


def test_browser_uses_current_employer_when_linked_structured_details_are_stale():
    url = 'https://www.linkedin.com/jobs/view/741'
    data = {'title': 'Data Engineer', 'company': 'New employer', 'description': DESCRIPTION,
            'json_ld': [json.dumps(dict(POSTING, url=url))]}
    job, _ = browser_posting({'url': url, 'job_data': data})
    assert job['company'] == 'New employer'
    assert not job.get('location')


@pytest.mark.asyncio
async def test_redirect_keeps_original_discovery_url_and_final_identity(monkeypatch):
    import httpx

    alias = 'https://workshop.example.org/go/741'
    async def fetch(url, **options):
        return httpx.Response(200, text=detail(POSTING), request=httpx.Request('GET', URL))

    monkeypatch.setattr(discovery, 'fetch', fetch)
    job = await discovery.import_url(alias)
    assert job['company'] == 'Workshop'
    assert job['url'] == job['external_key'] == URL
    assert job['discovery_url'] == alias
    assert job['provenance']['requisition'] == 'jsonld.identifier'
    assert job['provenance']['posted_at'] == 'jsonld.datePosted'


@pytest.mark.parametrize(('href', 'label', 'expected'), [
    ('/positions/741/apply', 'Apply', URL + '/apply'),
    (URL + '/application?utm_medium=posting', 'Apply now', URL + '/application'),
    (URL, 'Apply to DATA-741', URL),
])
def test_only_explicit_apply_links_for_this_posting_are_routes(href, label, expected):
    content = (
        '<a href="https://elsewhere.example.org/positions/741/apply">Apply to DATA-741</a>'
        '<a href="/positions/7410/apply">Apply to DATA-7410</a>'
        f'<a href="{href}">{label}</a>'
    )
    job = discovery.parse_job_page(URL, detail(POSTING, content))
    assert job['apply_url'] == expected
    assert job['url'] == URL


@pytest.mark.parametrize('content', [
    '',
    '<a href="/careers">Apply</a>',
    '<a href="#">Apply to DATA-741</a>',
    '<a href="/positions/741">Apply</a>',
    '<a href="/positions/741/apply">Apply to DATA-7410</a>',
    '<a href="/positions/7410/apply">Apply to DATA-741</a>',
    '<a href="/positions/741/apply">How to apply</a>',
    '<a href="/positions/741/apply?job=7410">Apply</a>',
    '<a href="/positions/741/apply?next=https://click.example.com">Apply</a>',
    '<a href="//click.example.com/positions/741/apply">Apply to DATA-741</a>',
    '<a href="https://careers.example.org:8443/positions/741/apply">Apply</a>',
    '<a href="https://other@careers.example.org/positions/741/apply">Apply</a>',
    '<a href="javascript:alert(1)">Apply</a>',
    '<a href="https://[invalid">Apply</a>',
    '<aside><a href="/positions/741/apply">Apply</a></aside>',
    '<a href="/positions/741/apply" aria-hidden="true">Apply</a>',
    '<a href="/positions/741/apply" style="display:none">Apply</a>',
    '<a href="/positions/741/apply">Apply</a><a href="/positions/741/application">Apply</a>',
])
def test_unsupported_or_ambiguous_controls_leave_the_route_unknown(content):
    job = discovery.parse_job_page(URL, detail(POSTING, content))
    assert job['apply_url'] == ''
    assert job['url'] == URL


@pytest.mark.asyncio
async def test_relative_link_uses_the_actual_document_path(monkeypatch):
    import httpx
    async def fetch(url, **kwargs):
        return httpx.Response(200, text=detail(POSTING, '<a href="apply">Apply</a>'),
                              request=httpx.Request('GET', URL + '/'))
    monkeypatch.setattr(discovery, 'fetch', fetch)
    job = await discovery.import_url(URL)
    assert job['url'] == URL and job['apply_url'] == URL + '/apply'


def test_unstructured_employer_page_does_not_imply_a_verified_apply_url():
    job = discovery.parse_job_page(URL, f'<h1>Data Engineer</h1><main>{DESCRIPTION}</main>')
    assert job['apply_url'] == ''
    assert job['url'] == URL


@pytest.mark.parametrize(('url', 'button', 'method'), [
    ('https://www.linkedin.com/jobs/view/741', 'Easy Apply', 'quick_apply'),
    ('https://www.indeed.com/viewjob?jk=1234567890abcdef', 'Apply', 'unknown'),
    ('https://app.joinhandshake.com/stu/jobs/741', 'Apply', 'unknown'),
    ('https://wellfound.com/jobs/741-data-engineer', 'Apply', 'employer_site'),
])
def test_explicit_native_controls_preserve_board_entry_without_expanding_access(url, button, method):
    data = {'title': 'Data Engineer', 'company': 'Workshop', 'description': DESCRIPTION, 'buttons': [button]}
    job, observed = browser_posting({'url': url, 'job_data': data})
    assert job['apply_url'] == url
    assert observed == method


@pytest.mark.parametrize(('url', 'buttons'), [
    (URL, ['Apply']),
    ('https://wellfound.com/company/workshop', ['Apply']),
    ('https://www.linkedin.com/jobs/view/741', ['How to apply']),
    ('https://www.linkedin.com/jobs/view/741', []),
])
def test_browser_without_a_verified_posting_control_preserves_only_the_entry_url(url, buttons):
    data = {'title': 'Data Engineer', 'company': 'Workshop', 'description': DESCRIPTION, 'buttons': buttons}
    job, _ = browser_posting({'url': url, 'job_data': data})
    assert job['apply_url'] == ''
    assert job['url'] == url


@pytest.mark.parametrize('control', [
    '<base href="https://tracking.example.org"><a href="/positions/741/apply">Apply</a>',
    '<a href="/positions/741/apply" aria-disabled="true">Apply</a>',
    '<a href="/positions/741/apply" download>Apply</a>',
    '<a href="/positions/741/apply"><span hidden>Apply</span></a>',
])
def test_disabled_hidden_or_rebased_control_is_not_an_application_destination(control):
    assert not discovery.parse_job_page(URL, detail(POSTING, control))['apply_url']


def test_board_help_control_does_not_prove_a_native_route():
    data = {'title': 'Data Engineer', 'company': 'Workshop', 'description': DESCRIPTION,
            'buttons': ['How does Easy Apply work?']}
    job, method = browser_posting({'url': 'https://www.linkedin.com/jobs/view/741', 'job_data': data})
    assert not job['apply_url']
    assert method == 'unknown'


def test_published_same_posting_route_without_metadata():
    html = f'<main><h1>Data Engineer</h1>{DESCRIPTION}<a href="/positions/741/apply">Apply</a></main>'
    assert discovery.parse_job_page(URL, html)['apply_url'] == URL + '/apply'


def test_inert_control_is_not_a_route():
    html = detail(POSTING, '<div inert><a href="/positions/741/apply">Apply</a></div>')
    assert not discovery.parse_job_page(URL, html)['apply_url']


def test_foreign_board_marker_does_not_prove_a_native_route():
    data = {'title': 'Data Engineer', 'company': 'Workshop', 'description': DESCRIPTION, 'quick_apply': True}
    job, method = browser_posting({'url': 'https://www.linkedin.com/jobs/view/741', 'job_data': data})
    assert method == 'unknown'
    assert not job['apply_url']


@pytest.mark.asyncio
async def test_read_only_browser_scopes_controls_to_current_posting(tmp_path, monkeypatch):
    import os
    from unittest.mock import AsyncMock
    from playwright.async_api import async_playwright
    from tools.isolated import require_isolation
    from app import research_access

    if not os.environ.get('CAREER_PARENT_NETWORK'):
        pytest.skip('Use the isolated offline browser')
    require_isolation()
    monkeypatch.setattr(research_access, 'public_url', AsyncMock())
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(executable_path='/usr/bin/google-chrome')
        try:
            reader = research_access.GuardedBrowser(tmp_path, {})
            reader.auth_blocked = {}
            reader.context = await browser.new_context(service_workers='block')
            document = f'''<article><h1>Data Engineer</h1><div id="job-details">{DESCRIPTION}</div>
                <button>Apply</button><button disabled>Easy Apply</button>
                <section inert><button>Quick Apply</button></section></article>
                <aside><button data-indeed-apply-jobid="999">Apply on Indeed</button></aside>'''
            await reader.context.route('**/*', lambda route: route.fulfill(content_type='text/html', body=document))
            page = await reader.read('https://www.linkedin.com/jobs/view/741')
            assert page['job_data']['buttons'] == ['Apply']
            assert not page['job_data'].get('quick_apply')
        finally:
            await browser.close()

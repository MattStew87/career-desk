"""Only a posting-specific route identifies the same opening across sources."""
from concurrent.futures import ThreadPoolExecutor

import pytest

from app import company_policy
from app.discovery import job_key
from app.job_import import existing_job
from test_core import store
from test_daily_sessions import setup, start


def posting(number, application='', **fields):
    url = f'https://fixture.example.test/jobs/{number}'
    return dict(company='Example Organization', title='Data Engineer', status='discovered',
                url=url, apply_url=application, description=f'Role number {number}.') | fields


@pytest.mark.parametrize('link', ['/', '/apply', '/application/', '/jobs/apply', '/careers',
                                 '/apply?utm_campaign=xyz', '/careers/apply?tracking=1',
                                 '/en-US/careers/apply', '/fr/jobs/apply-now'])
def test_shared_entry_point_does_not_identify_a_job(store, link):
    setup(store)
    start(store)
    common = 'https://fixture.example.test' + link
    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = pool.map(lambda n: store.upsert_job(posting(n, common)), (1, 2))
    assert first[1] and second[1] and first[0] != second[0]
    assert not store.upsert_job(posting(1, common))[1]
    assert not store.one('SELECT 1 FROM posting_identity WHERE identity=?', (job_key(common),))
    # Intake separation must not loosen the submission guard for an ambiguous shared route.
    store.update_job(first[0], submission_state='pending', status='uncertain')
    assert not company_policy.preview(store, second[0])['allowed']
    assert not company_policy.check(store, second[0])['allowed']


@pytest.mark.parametrize('host', ['jobs.ashbyhq.com', 'jobs.lever.co', 'jobs.eu.lever.co',
                                  'boards.greenhouse.io', 'job-boards.greenhouse.io'])
def test_board_link_is_not_a_posting(store, host):
    setup(store)
    start(store)
    link = f'https://{host}/employer/'
    store.upsert_job(posting(1, link))
    assert store.upsert_job(posting(2, link))[1]


@pytest.mark.parametrize('path', ['/apply?jobId=123', '/jobs/123/apply', '/apply/123',
                                  '/careers?requisition=ABC-22'])
def test_specific_application_link_remains_a_shared_identity(store, path):
    setup(store)
    start(store)
    common = 'https://fixture.example.test' + path
    jid, _ = store.upsert_job(posting(1, common))
    assert store.upsert_job(posting(2, common)) == (jid, False)


def test_ats_identity_is_scoped_to_the_provider():
    for hostname in ['greenhouse.io.example.test', 'notashbyhq.com', 'lever.co.example.test']:
        url = f'https://{hostname}/jobs/41321'
        assert job_key(url) == url


def test_lookalike_identity_cannot_own_a_genuine_ats_link(store):
    broken = 'https://jobs.lever.co.example.test/employer/post999'
    verified = 'https://jobs.lever.co/employer/post999'
    key = job_key(verified)
    legacy, _ = store.upsert_job(dict(posting(1, broken, url=broken, external_key=key), status='skipped'))
    setup(store)
    start(store)
    prior = store.job(legacy)
    assert store.upsert_job(posting(9, broken, url=broken, external_key=key)) == (legacy, False)
    assert not existing_job(store, verified)
    actual, new = store.upsert_job(posting(2, verified, url=verified, external_key=key))
    assert new and actual != legacy and store.job(legacy) == prior
    assert existing_job(store, verified) == actual
    assert store.upsert_job(posting(2, verified, url=verified, external_key=key)) == (actual, False)


def test_real_feed_key_owns_its_custom_employer_url(store):
    custom = 'https://fixture.example.test/jobs/9831'
    key = 'greenhouse:9831'
    jid, _ = store.upsert_job(dict(posting(1, custom, url=custom, external_key=key), status='skipped',
                                     source='greenhouse:fixture'))
    setup(store)
    start(store)
    official = 'https://boards.greenhouse.io/fixture/jobs/9831'
    assert existing_job(store, official) == jid
    assert store.upsert_job(posting(2, official, url=official, external_key=key)) == (jid, False)


def test_existing_genuine_url_takes_precedence_over_legacy_host_collision(store):
    setup(store)
    start(store)
    wrong = 'https://notashbyhq.com/employer/job-402'
    real = 'https://jobs.ashbyhq.com/employer/job-402'
    misleading, _ = store.upsert_job(posting(1, wrong, url=wrong))
    candidate = posting(2, real, url=real)
    original, _ = store.upsert_job(candidate)
    store.execute('UPDATE posting_identity SET job_id=? WHERE identity=?', (misleading, job_key(real)))
    assert existing_job(store, real) == original
    assert store.upsert_job(candidate) == (original, False)


@pytest.mark.parametrize("path", ["/org", "/org/jobs/1122"])
def test_legacy_alias_requires_correct_provider_posting(store, path):
    setup(store)
    start(store)
    spoof = "https://greenhouse.io.example.test/jobs/7755"
    verified = "https://boards.greenhouse.io/org/jobs/7755"
    key = job_key(verified)
    legacy, _ = store.upsert_job(posting(1, "https://boards.greenhouse.io" + path,
                                         url=spoof, external_key=key))
    assert not existing_job(store, verified)
    new, inserted = store.upsert_job(posting(2, verified, url=verified, external_key=key))
    assert inserted and new != legacy

"""Repost suppression must remain conservative across employers, gates and sessions."""
from concurrent.futures import ThreadPoolExecutor

import pytest

from app import company_policy, sessions
from app.job_import import existing_job
from app.sessions.engine import tick, dashboard
from test_core import store
from test_daily_sessions import setup, start

TEXT = (
    'Build event pipelines and durable retry queues for a network of international suppliers. '
    'Maintain the streaming API, ingestion health and audit trail. Work directly with product '
    'teams to automate the matching of returns to shipments, and implement Python integrations '
    'with the warehouse system. Track delivery latency and support the query service.'
)


def role(number, **changes):
    return dict(title='Data Engineer', company='Fixture Labs', status='discovered', description=TEXT,
                location='Boston, MA', url=f'https://www.linkedin.com/jobs/view/{8413000000+number}') | changes


@pytest.mark.parametrize('right', [
    {'location': 'Boston, Massachusetts', 'company': 'Fixture Labs, LLC'},
    {'location': ''},
    {'description': TEXT + ' Job ID: EX-97844'},
    {'description': TEXT.replace('international suppliers', 'international suppliers!')},
    {'description': TEXT.replace('international suppliers', 'international vendors') + ' Further details available.'},
])
def test_repost_does_not_create_a_second_candidate(store, right):
    setup(store)
    start(store)
    first, new = store.upsert_job(role(1))
    assert new
    copy = role(2, **right)
    assert store.upsert_job(copy) == (first, False)
    assert existing_job(store, copy['url']) == first
    assert store.job(first)['url'] == role(1)['url']


@pytest.mark.parametrize('left, right', [
    ({}, {'location': 'Cambridge, MA'}),
    ({}, {'company': 'Fixture Labs UK'}),
    ({}, {'title': 'Data Engineer III'}),
    ({}, {'title': 'Data Engineer, Analytics'}),
    ({}, {'description': TEXT + ' Must already hold an active TS/SCI clearance.'}),
    ({}, {'description': TEXT + ' Team: International Sales'}),
    ({'description': 'Hiring now.'}, {'description': 'Hiring now.'}),
    ({'description': TEXT + ' Req ID: DE-12345'}, {'description': TEXT + ' Req ID: DE-12346'}),
    ({'description': TEXT + ' Job Number 55712'}, {'description': TEXT + ' Job Number 55713'}),
    ({'url': 'https://jobs.lever.co/fixture/2643'}, {'url': 'https://jobs.lever.co/fixture/2644'}),
    ({'location': 'Remote US'}, {'location': 'Remote US, New York residents only'}),
    ({'location': 'Remote US'}, {'location': 'Remote UK (HQ Boston, MA)'}),
    ({'location': 'Boston, MA'}, {'location': 'Boston, UK'}),
    ({'location': 'US'}, {'location': 'Denver, CO'}),
    ({'description': TEXT + ' Build the Eastbound service.'}, {'description': TEXT + ' Build the Westbound service.'}),
    ({'description': TEXT + ' Requisition #AR 66123'}, {'description': TEXT + ' Requisition #AR 66124'}),
    ({'description': TEXT + ' Work in Payments'}, {'description': TEXT + ' Work in Identity'}),
    ({'description': TEXT + ' Own the billing pipeline.'}, {'description': TEXT + ' Own the fraud pipeline.'}),
    ({'description': TEXT + ' Salary is $80,000.'}, {'description': TEXT + ' Salary is $120,000.'}),
])
def test_close_openings_remain_separate(store, left, right):
    setup(store)
    start(store)
    original, _ = store.upsert_job(role(3, **left))
    second, new = store.upsert_job(role(4, **right))
    assert new and original != second


@pytest.mark.parametrize('a,b', [
    ('Remote U.S.', 'Remote USA'),
    ('Washington DC', 'Washington, District of Columbia'),
    ('Remote U.S.A. (headquarters in Boston)', 'Remote United States'),
    ('Remote · United States of America', 'Remote · U.S.'),
])
def test_geographic_abbreviations_do_not_create_new_positions(store, a, b):
    setup(store)
    start(store)
    original, _ = store.upsert_job(role(3, location=a))
    assert store.upsert_job(role(4, location=b)) == (original, False)


def test_matching_requisition_across_boards_can_survive_an_edit(store):
    setup(store)
    start(store)
    first, _ = store.upsert_job(role(1, description=TEXT + ' Requisition number ENG-92184'))
    mirror = role(2, url='https://openings.example.test/12345',
                  description=TEXT + ' Do you enjoy working with data? Details below. Req ID: ENG-92184')
    assert store.upsert_job(mirror) == (first, False)


def test_historic_alert_shape_and_concurrent_intake(store):
    setup(store)
    start(store)
    text = 'Remote within the United States. ' + TEXT
    # Identical remote duties, one nationwide card and one U.S. city, different board IDs.
    postings = [role(1, description=text, location='United States'),
                role(2, description=text, location='Denver, CO')]
    with ThreadPoolExecutor(max_workers=2) as pool:
        pair = list(pool.map(store.upsert_job, postings))
    assert pair[0][0] == pair[1][0] and sum(added for _, added in pair) == 1
    assert len(store.rows('SELECT * FROM batch_item')) == 1


@pytest.mark.parametrize('state', ['pending', 'confirmed'])
def test_do_not_reapply_under_a_new_posting_id_or_change_evidence(store, state):
    old, _ = store.upsert_job(role(1, status='uncertain' if state == 'pending' else 'applied',
                                    submission_state=state))
    saved = store.job(old)
    setup(store)
    start(store)
    assert store.upsert_job(role(2)) == (old, False)
    assert store.job(old) == saved
    assert not store.rows('SELECT * FROM batch_item')
    manual, _ = store.upsert_job(role(3, status='saved'))
    assert not company_policy.preview(store, manual)['allowed']
    assert not company_policy.check(store, manual, reserve=True)['allowed']
    assert not store.one('SELECT 1 FROM company_slot WHERE job_id=?', (manual,))


def test_previously_selected_repost_keeps_its_history(store):
    setup(store)
    start(store)
    jid, _ = store.upsert_job(role(1))
    store.update_job(jid, status='matched', fit={'score': 88, 'role_track': 'data'})
    tick(store)
    batch = dashboard(store)
    sessions.action(store, 'finish', {'id': batch['id'], 'skip_all': True})
    start(store)
    assert store.upsert_job(role(2)) == (jid, False)
    assert dashboard(store)['searched'] == 0


def test_provisional_alias_can_be_corrected_with_stronger_evidence(store):
    setup(store)
    start(store)
    first, _ = store.upsert_job(role(1))
    assert store.upsert_job(role(2)) == (first, False)
    updated = role(2, description=TEXT + ' Department: Enterprise accounts.')
    second, new = store.upsert_job(updated)
    assert new and second != first
    assert existing_job(store, updated['url']) == second


@pytest.mark.parametrize('prefix', [
    'The role cannot be performed remote within the US. ',
    'Orientation is remote in the United States. Then report to your local office. ',
])
def test_negative_remote_statement_is_not_proof_of_compatible_locations(store, prefix):
    setup(store)
    start(store)
    text = prefix + TEXT
    first, _ = store.upsert_job(role(1, location='United States', description=text))
    other, added = store.upsert_job(role(2, location='Denver, CO', description=text))
    assert added and other != first


def test_soft_identity_is_bound_to_the_original_search(store):
    setup(store)
    start(store)
    first, _ = store.upsert_job(role(1))
    assert store.upsert_job(role(2)) == (first, False)
    sessions.action(store, 'finish', {'id': dashboard(store)['id']})
    start(store)
    assert store.upsert_job(role(1)) == (first, True)
    assert existing_job(store, role(2)['url']) is None

@pytest.mark.asyncio
async def test_import_history_does_not_extend_a_provisional_identity(store):
    from app.job_import import import_posting
    setup(store)
    start(store)
    first, _ = store.upsert_job(role(1))
    copy = role(2)
    page = dict(url=copy['url'], job_data=copy)
    assert await import_posting(store, None, {'url': copy['url']}, prefetched=page) == first
    store.update_job(first, status='matched', fit={'score':88})
    tick(store)
    sessions.action(store, 'finish', {'id': dashboard(store)['id'], 'skip_all': True})
    start(store)
    assert existing_job(store, copy['url']) is None
    page['job_data'] = role(2, description=TEXT + ' Department: Facilities.')
    updated = await import_posting(store, None, {'url': copy['url']}, prefetched=page)
    assert updated and updated != first
    assert existing_job(store, copy['url']) == updated

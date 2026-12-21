import json

from app.store import Store


POSTING = dict(url='https://careers.example.org/job/41', company='Example', title='Data Engineer',
               discovery_url='https://example.org/vacancy', requisition='REQ-0041',
               provenance={'requisition': 'jsonld.identifier'})


def test_saved_evidence_survives_grading_and_repeated_import(tmp_path):
    store = Store(tmp_path)
    jid, _ = store.upsert_job(POSTING)
    duplicate, created = store.upsert_job(dict(POSTING, requisition='wrong', discovery_url=''))
    assert duplicate == jid and not created
    store.update_job(jid, requirements={'remote': 'yes'})
    store.update_job(jid, requirements=json.dumps({'remote': 'no', 'posting': {}}))
    job = store.job(jid)
    assert job['requirements']['remote'] == 'no'
    assert job['requirements']['posting'] == {
        'requisition': 'REQ-0041', 'posting_url': POSTING['url'],
        'discovery_url': POSTING['discovery_url'], 'provenance': POSTING['provenance'],
    }
    assert job['requisition'] == 'REQ-0041'


def test_unpicked_overflow_keeps_existing_posting_metadata(tmp_path):
    store = Store(tmp_path)
    store.set('daily_sessions', True)
    def open_batch(batch):
        store.execute("INSERT INTO daily_batch(id,day,state,started,profile_version) VALUES (?, 'day','searching',1000,1)", (batch,))
    open_batch('first')
    jid, _ = store.upsert_job(dict(POSTING, status='discovered'))
    store.execute("UPDATE daily_batch SET state='finished'")
    open_batch('second')
    assert store.upsert_job(dict(url=POSTING['url'], title='Data Engineer', status='discovered')) == (jid, True)
    assert store.job(jid)['requirements']['posting']['requisition'] == 'REQ-0041'


def test_unrelated_jobs_and_settings_retain_their_original_shape(tmp_path):
    store = Store(tmp_path)
    jid, _ = store.upsert_job({'title': 'Engineer'})
    store.update_job(jid, requirements={'remote': 'yes'})
    job = store.job(jid)
    assert job['requirements'] == {'remote': 'yes'}
    assert 'requisition' not in job

from unittest.mock import AsyncMock

import pytest

from app import discovery, matching, roles
from app.profile import Profile
from app.store import now
from test_core import store


def job(title, **fields):
    return {'title': title, 'company': 'Example', 'location': 'Remote US', **fields}


@pytest.mark.parametrize('title', [
    'AI Engineer', 'AI Operations Engineer', 'AI Systems Design Architect', 'AI Technical Consultant', 'AI Solutions Engineer',
    'AI Enablement Engineer', 'AI Workflow Engineer', 'Agentic Systems Engineer',
    'Forward Deployed Engineer, AI', 'Business Systems Engineer, AI',
    'Blockchain Parser Developer', 'Onchain Analytics Engineer',
    'Software Engineer II, Data Infrastructure', 'Associate Backend Engineer',
    'Data Engineer', 'Data Engineer II', 'Data Pipeline Engineer', 'ETL Engineer',
    'AI Data Engineer', 'Data Engineer, AI', 'Crypto Data Engineer',
])
def test_new_builder_titles_reach_responsibility_evaluation(title):
    assert discovery.title_candidate(title)
    assert matching.hard_exclusion(job(title), Profile().model_dump()) is None


@pytest.mark.parametrize('title,fields', [
    ('Senior AI Systems Architect', {}), ('Staff Blockchain Engineer', {}),
    ('AI Sales Engineer', {}), ('AI Solutions Engineer, Pre-sales', {}),
    ('AI Hardware Engineer', {}), ('AI Architect', {'location': 'Remote UK'}),
    ('AI Integration Engineer', {'location': 'Boston, Hybrid'}),
    ('Senior Data Engineer', {}), ('Data Engineer', {'location': 'Remote UK'}),
    ('Data Engineer', {'location': 'Boston, Hybrid'}), ('Data Analyst', {}),
])
def test_expansion_keeps_existing_scope_and_level_gates(title, fields):
    assert matching.hard_exclusion(job(title, **fields), Profile().model_dump())


def test_blockchain_data_roles_can_be_generic_titles():
    posting = job('Data Engineer', description='Decode Solana transactions into indexed data feeds.')
    assert matching.hard_exclusion(posting, Profile().model_dump()) is None


def test_ai_roles_precede_other_eligible_families_without_crypto_boost():
    postings = [job('Data Engineer'), job('Data Pipeline Engineer'), job('ETL Engineer'),
                job('Backend Engineer'),
                job('Blockchain Indexing Engineer'), job('Protocol Data Engineer'),
                job('Backend Engineer', description='Build a cryptocurrency exchange.'),
                job('Developer Tools Engineer'), job('PostgreSQL Engineer'),
                job('Platform Engineer'), job('DevOps Engineer'), job('SRE'),
                job('Site Reliability Engineer'), job('Database Reliability Engineer')]
    assert len({matching.evaluation_priority(p) for p in postings}) == 1
    assert matching.evaluation_priority(job('AI Workflow Engineer')) < matching.evaluation_priority(postings[0])


def test_all_roles_page_titles_are_primary_search_defaults():
    assert roles.SECONDARY == ''
    for title in roles.TARGETS.split('; '):
        posting=job(title)
        assert discovery.title_candidate(title), title
        assert matching.hard_exclusion(posting, Profile().model_dump()) is None, title
        assert matching.evaluation_priority(posting) == (-5 if roles.is_ai_role(posting) else 0), title


@pytest.mark.asyncio
async def test_discovery_queues_ai_and_crypto_alongside_backend(store, monkeypatch):
    store.set('preferences', {'paused': False})
    store.set('profile', Profile().model_dump())
    store.set('source_expansion_at', now())
    store.execute('INSERT INTO source(id,kind,name,locator) VALUES(?,?,?,?)', ('roles', 'ashby', 'Example', 'example'))
    titles = ['Backend Engineer', 'AI Technical Consultant', 'Blockchain Indexing Engineer', 'Data Engineer',
              'AI Sales Engineer', 'Senior AI Architect']
    monkeypatch.setattr(discovery, 'fetch_source', AsyncMock(return_value=[
        job(t, source='ashby:example', external_key=t) for t in titles
    ]))
    assert await discovery.scan(store) == 4
    assert [store.job(store.claim()['job_id'])['title'] for _ in range(4)] == [titles[1],titles[0],titles[2],titles[3]]
    assert not store.rows('SELECT * FROM usage')


@pytest.mark.parametrize('kind', ['evaluate', 'apply'])
def test_queue_uses_role_priority_but_preserves_explicit_priority_and_delay(store, kind):
    general, _ = store.upsert_job(job('Full Stack Engineer'))
    core, _ = store.upsert_job(job('AI Technical Consultant'))
    manual, _ = store.upsert_job(job('Platform Engineer'))
    delayed, _ = store.upsert_job(job('Blockchain Indexing Engineer'))
    general_run = store.enqueue(kind, general)
    core_run = store.enqueue(kind, core)
    manual_run = store.enqueue(kind, manual, priority=-10)
    store.enqueue(kind, delayed, delay=60, priority=-20)
    assert store.enqueue(kind, core) == core_run
    claimed=[]
    for _ in range(3):
        run=store.claim();claimed.append(run['id']);store.finish(run['id'])
    assert claimed == [manual_run, core_run, general_run]
    assert store.claim() is None


def test_role_priority_does_not_reorder_pipeline_stages(store):
    crypto, _ = store.upsert_job(job('Blockchain Indexing Engineer'))
    regular, _ = store.upsert_job(job('SRE'))
    evaluation = store.enqueue('evaluate', crypto)
    application = store.enqueue('apply', regular)
    mail = store.enqueue('mail')
    assert [store.claim()['id'] for _ in range(3)] == [mail, application, evaluation]

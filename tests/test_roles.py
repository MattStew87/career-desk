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
    assert [roles.family(p) for p in postings]==[
        'data','data','data','software','data','data','software','software','data',
        'other','other','other','other','data']
    assert roles.family(job('Backend Engineer',description='Build scalable data pipelines.'))=='data'
    assert roles.family(job('Software Engineer',description='Develop AI agents.'))=='ai'
    assert roles.family(job('Software Engineer',description='We use AI tools for coding.'))=='software'


def test_ordered_search_defaults():
    from collections import Counter
    assert Counter(roles.family(job(roles.search_focus(i))) for i in range(10))=={'ai':5,'data':4,'software':1}
    assert set(roles.search_focus(i) for i in range(500))==set(sum([roles.TITLES[k] for k in ('ai','data','software')],[]))
    assert 'Priority 2' in matching.MATCH_PROMPT
    for title in (roles.TARGETS+'; '+roles.SECONDARY).split('; '):
        posting=job(title)
        assert discovery.title_candidate(title),title
        assert matching.hard_exclusion(posting,Profile().model_dump()) is None,title
        assert (roles.family(posting) in ('ai','data'))==(title in roles.TARGETS.split('; '))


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
    assert [store.job(store.claim()['job_id'])['title'] for _ in range(4)] == [titles[1],titles[2],titles[3],titles[0]]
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

@pytest.mark.parametrize('title',[
    'Machine Learning Engineer, Assistance Engineering','AI/ML Engineer','Applied ML Engineer',
    'ML Infrastructure Engineer','MLOps Engineer','Software Engineer, Machine-Learning',
    'Research Engineer, Post-Training','LLM Inference Engineer','AI Model Optimization Engineer'])
def test_ml_is_excluded_even_with_ai_title(title):
    posting=job(title,description='Build AI agents.')
    assert not roles.title_candidate(title)
    assert not roles.is_ai_role(posting)
    assert roles.family(posting)=='other'
    assert matching.hard_exclusion(posting,{})


@pytest.mark.parametrize('description',[
    'You will train large language models.', 'Fine-tune foundation models.',
    'Build and train machine learning models.', 'Develop predictive models for ranking.'])
def test_ai_title_does_not_override_training_duties(description):
    assert matching.hard_exclusion(job('AI Engineer',description=description),{})


@pytest.mark.parametrize('title,description,expected',[
    ('Software Engineer','Build retrieval-augmented generation features using existing models.','ai'),
    ('Applied AI Engineer','Build LLM-powered tools without training models.','ai'),
    ('Data Engineer','Build ingestion pipelines for the machine learning team.','data'),
    ('Software Engineer','Collaborate with ML engineers who train models.','software')])
def test_applied_work_and_incidental_ml_remain_eligible(title,description,expected):
    posting=job(title,description=description)
    assert not matching.hard_exclusion(posting,{})
    assert roles.family(posting)==expected


def test_prior_match_cannot_submit_ml_role(store):
    from app.browser import BrowserRunner
    jid,_=store.upsert_job(job('ML Engineer',status='matched',url='https://example.org/job'))
    with pytest.raises(ValueError,match='Machine learning roles'):
        BrowserRunner(store,None,None).reserve_submission(jid,'https://example.org/job',human=True)
    assert store.job(jid)['submission_state']=='none'

import pytest
from test_core import store,client
from app import workflow,knowledge,answers,location_policy
from app.answer_search import groups,ranking


def question(s,company,q,**extra):
    jid,_=s.upsert_job(dict(company=company,title='Engineer',status='needs_you'))
    return s.task('browser','Question','',jid,details=dict(question=q,**extra)),jid


def test_share_and_batch(client):
    s=client.app.state.store
    s.set('application_drain',{'enabled':True,'completed_at':1})
    q='Have you used a hosted repository?'
    tid,j=question(s,'Example',q)
    other,k=question(s,'Example',q)
    third,_=question(s,'Another',q)
    question(s,'Example',q,options=['Yes','No'])
    assert [r['id'] for r in groups.peers(s,tid)]==[other]
    with pytest.raises(ValueError):workflow.queue_answer(s,tid,'No',q,related=[third])
    result=client.post('/api/tasks/'+tid+'/answer',json={'answer':'no','question':q,'related':[other]})
    assert result.status_code==200
    assert all(s.get('question_resolution:'+x)['answer']=='No' for x in (j,k))
    assert s.one('SELECT count(*) n FROM task WHERE state="open"')['n']==2
    assert s.claim(('apply','answer')) is None
    assert not s.rows('SELECT * FROM run')


def test_cleanup_independent_of_batch(store):
    store.set('application_drain',{'enabled':True,'completed_at':1})
    tid,j=question(store,'Example','Describe your work')
    workflow.queue_answer(store,tid,'I wrote scripts','Describe your work')
    assert store.claim(('answer',))['job_id']==j
    assert not store.claim(('apply',))


@pytest.mark.parametrize('q',['Do you consent to recording?','Can you travel for this role?','Do you agree?'])
def test_consent_scope(q):
    assert not groups.identity({'question':q})


def test_retrieval(client):
    s=client.app.state.store
    aid=answers.save_clean(s,'Would you relocate outside approved areas where only remote work is acceptable?','No')
    answers.save_clean(s,'Can you work in a hybrid environment?','Yes')
    for q in ['Would you move to Austin?', 'Can you commute to Denver?']:
        result=knowledge.search(s,q)['evidence']
        assert aid in result[0]['source']
        assert aid in client.post('/api/answers/search',json={'query':q}).json()
    assert ranking.fulltext(('running',)).execute("SELECT count(*) FROM docs WHERE docs MATCH 'run'").fetchone()[0]==1


@pytest.mark.parametrize('location,text,blocked',[
 ('Arlington, VA · Hybrid','',False),('Cambridge, MA · Hybrid','',False),
 ('San Francisco or Remote (US)','Relocation is optional.',False),
 ('Remote','You must relocate to Austin.',True),('New York · Hybrid','',True),
 ('Washington, DC','You must relocate to Denver.',True),
 ('Remote','No relocation required.',False)])
def test_office_guard(location,text,blocked):
    assert bool(location_policy.blocker(dict(location=location,description=text),dict(remote_only=True,nonremote_locations=location_policy.CITIES)))==blocked


def test_direct_scope():
    from app.answer_search.rules import direct
    rules=[dict(id='1',question='Have you ever worked for or been employed by any company other than Acme and Example?',answer='No'),
           dict(id='2',question='Citizenship?',answer='I have always been a citizen of the United States.')]
    assert direct('Have you worked for Other?', 'Other',{},rules)['answer']=='No'
    assert not direct('Have you worked for Acme?', 'Acme',{},rules)
    assert not direct('Have you worked for Acme?', 'Other',{},rules)
    assert direct('Are you a US citizen?', 'Other',{},rules)['answer']=='Yes'
    assert not direct('Are you a US permanent resident?', 'Other',{},rules)
    assert not direct('Are you a US citizen or visa holder?', 'Other',{},rules)


@pytest.mark.asyncio
async def test_answer_completion_wakes_all_listeners(store):
    import asyncio,json
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from app.worker import Worker
    tid,jid=question(store,'Example','Describe your coding work')
    store.set('application_drain',{'enabled':True,'completed_at':1})
    workflow.queue_answer(store,tid,'I built a website','Describe your coding work')
    worker=Worker(store,SimpleNamespace(decide=AsyncMock(return_value={'answer':'I built a website.'})),None,None,None)
    assert not await worker.wait_for_answer(tid,.01)
    watchers=[asyncio.create_task(worker.wait_for_answer(tid)) for _ in range(2)]
    await asyncio.sleep(0)
    assert len(worker.answer_waiters[tid])==2
    await worker.perform(store.claim(('answer',)))
    assert all(await asyncio.wait_for(asyncio.gather(*watchers),1))
    assert await worker.wait_for_answer(tid,.01)
    assert not worker.answer_waiters
    assert store.get('question_resolution:'+jid)['answer']=='I built a website.'


@pytest.mark.parametrize('answer',['No','None','N/A','Yes','A'])
def test_short_answers_do_not_wait_for_worker(store,answer):
    tid,jid=question(store,'Example','Which option?')
    store.set('application_drain',{'enabled':True,'completed_at':1})
    workflow.queue_answer(store,tid,answer,'Which option?')
    assert store.get('question_resolution:'+jid)['answer']==answer
    assert not store.rows("SELECT * FROM run")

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


@pytest.mark.asyncio
async def test_failed_rewrite_retries_without_sharing_or_accepting_stale_approval(store):
    import json
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    store.set('application_drain',{'enabled':True,'completed_at':1})
    q='Describe an engineering project'
    tid,jid=question(store,'Example',q)
    other,second=question(store,'Example',q)
    ai=SimpleNamespace(decide=AsyncMock(side_effect=[ValueError('Temporary failure'),{'answer':'I wrote a script.'}]))
    def draft():
        return json.loads(store.one('SELECT details FROM task WHERE id=?',(tid,))['details'])['answer_submission']
    async def prepare(token=None):
        workflow.queue_answer(store,tid,'wrote a script',q,preview_token=token,related=[other])
        run=store.claim(('answer',))
        await workflow.process_saved_answer(store,ai,json.loads(run['payload']))
        store.finish(run['id'])
        return draft()
    failed=await prepare()
    assert failed['state']=='failed' and failed['value']=='wrote a script'
    ready=await prepare(failed['token'])
    assert ready['state']=='preview' and ready['related']==[other]
    with pytest.raises(ValueError):
        workflow.queue_answer(store,tid,'old text',q,approve=True,preview_token=failed['token'])
    assert not store.rows('SELECT * FROM answer')
    assert not any(store.get('question_resolution:'+job) for job in (jid,second))
    workflow.queue_answer(store,tid,'I wrote a Python script.',q,approve=True,preview_token=ready['token'],related=[other])
    assert all(store.get('question_resolution:'+job)['answer']=='I wrote a Python script.' for job in (jid,second))
    assert not store.rows("SELECT * FROM run WHERE kind='apply'")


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
           dict(id='2',question='Citizenship?',answer='I am a citizen of the United States.')]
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
    draft=json.loads(store.one("SELECT details FROM task WHERE id=?",(tid,))['details'])['answer_submission']
    assert draft['draft']=='I built a website.' and not store.get('question_resolution:'+jid)
    assert not store.rows("SELECT * FROM answer")
    assert await knowledge.revisit_waiting(store,worker.ai)==0
    worker.ai.decide.assert_awaited_once()
    workflow.queue_answer(store,tid,draft['value'],draft['question'],approve=True,preview_token=draft['token'])
    assert store.get('question_resolution:'+jid)['answer']=='I built a website'


@pytest.mark.parametrize('answer',['No','None','N/A','Yes','A'])
def test_short_answers_do_not_wait_for_worker(store,answer):
    tid,jid=question(store,'Example','Which option?')
    store.set('application_drain',{'enabled':True,'completed_at':1})
    workflow.queue_answer(store,tid,answer,'Which option?')
    assert store.get('question_resolution:'+jid)['answer']==answer
    assert not store.rows("SELECT * FROM run")


def test_resume_retrieval_keeps_second_employer_dates_and_project_boundaries(store):
 text='''EXPERIENCE
First Example Jan 2025 – Nov 2026
Software Engineer
• Built Python services.
Second Example Dec 2021 – May 2024
Freelance Data Analyst
• Built SQL warehouse analytics and reconciled transaction data.
PROJECTS
Small Example Jan 2025 – Feb 2025
• Built a Python bot.
EDUCATION
Example University May 2025
Bachelor degree.'''
 text=text.replace('• Built Python services.','• Built Python services. '+('Maintained production request handlers and monitoring. '*40))
 store.execute('INSERT INTO document(id,name,kind,path,text,sha256,created_at,email,approved,purpose) VALUES(?,?,?,?,?,?,?,?,?,?)',('chronology','resume.pdf','pdf','documents/example.pdf',text,'fixture',1,'',1,'resume'))
 evidence=knowledge.search(store,'SQL warehouse analytics experience duration',limit=14,max_chars=7000)['evidence']
 matched=[row['text'] for row in evidence if 'Built SQL warehouse analytics' in row['text']]
 assert matched and all('Second Example Dec 2021 – May 2024' in row for row in matched)
 assert all('First Example Jan 2025' not in row for row in matched)
 projects=[row['text'] for row in evidence if 'Built a Python bot' in row['text']]
 assert all('Small Example Jan 2025 – Feb 2025' in row and 'Second Example' not in row for row in projects)

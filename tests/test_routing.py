import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from app import knowledge, models, matching
from app.profile import Preferences, Profile
from app.providers import AI, STR, object_schema
from app.mail import Gmail
from app.store import uid, now
from test_core import store, client
from test_workflow import fit_result


def fact(store,question,answer):
    store.execute('INSERT INTO answer VALUES(?,?,?,?,?)',(uid(),question,answer,'user',now()))


def test_retrieval_understands_aliases_preserves_negatives_and_limits_context(store):
    fact(store,'Please describe your experience with Kubernetes.','I have read about it, but never used it hands-on.')
    fact(store,'Describe your Go development experience.','I have never used Go.')
    for i in range(80): fact(store,f'Unrelated preference {i}',f'Unrelated response {i} '+'z '*80)
    result=knowledge.search(store,'Have you worked with k8s clusters?',max_chars=1200,limit=3)
    assert 'never used it hands-on' in json.dumps(result)
    assert result['context_characters']<=1200
    assert len(result['evidence'])<=3
    assert all('Unrelated' not in f['text'] for f in result['evidence'])
    assert all(f['source'].startswith('answer:') for f in result['evidence'])
    assert 'never used Go' in json.dumps(knowledge.search(store,'What is your Golang background?'))


def test_retrieval_updates_immediately_after_edit_or_deletion(store):
    fact(store,'When did you start college?','August 2021')
    assert 'August 2021' in json.dumps(knowledge.search(store,'University beginning date'))
    store.execute('UPDATE answer SET answer=?',('September 2021',))
    assert 'September 2021' in json.dumps(knowledge.search(store,'University beginning date'))
    store.execute('DELETE FROM answer')
    assert 'September 2021' not in json.dumps(knowledge.search(store,'University beginning date'))


def test_job_title_retrieval_keeps_employer_headers_and_excludes_project_titles(store,monkeypatch):
    resume={'id':'approved-resume','text':'''Candidate\nWork Experience\n\nExample Systems\nBoston, MA\nCo-Founder & Software Engineer\nJanuary 2024 – June 2025\n• '''+'Database ownership and production queries. '*60+'''\n\nExample Analytics\nBoston, MA\nData Analyst (Freelance)\nJanuary 2020 – June 2022\n• Analytics work.\nPersonal Projects\n\nExample Assistant\nA personal AI project.'''}
    monkeypatch.setattr(knowledge,'approved_resume',lambda *args:resume)
    fact(store,'How did you hear about this job?','LinkedIn')
    fact(store,'Have you previously worked for this employer?','Example Systems and Example Analytics are my only relevant employers.')
    result=knowledge.search(store,'What is your current or previous job title?',limit=5,max_chars=2500)
    headers=[r['text'] for r in result['evidence'] if ':employment:' in r['source']]
    assert any('Example Systems' in s and 'Co-Founder & Software Engineer' in s for s in headers)
    assert any('Example Analytics' in s and 'Data Analyst (Freelance)' in s for s in headers)
    assert all('Governance Intern' not in s for s in headers)
    assert result['context_characters']<=2500


@pytest.mark.asyncio
async def test_scoring_reuses_saved_facts_and_volume_mode_keeps_real_constraints(store):
    fact(store,'Can you attend international company events?','Yes, travel is acceptable.')
    store.set('profile',Profile(volume_mode=True,apply_with_missing_terms=True,auto_submit=True,salary_preferred_min=95000).model_dump())
    store.set('preferences',Preferences(paused=False,min_score=60).model_dump())
    for delta,expected in [({'score':68,'decision':'review'},'matched'),({'remote':'no'},'skipped'),({'eligible_location':'unclear'},'review'),({'salary_max':90000},'review')]:
        store.execute('DELETE FROM result_cache')  # This fixture changes the supplied evaluator result.
        jid,_=store.upsert_job({'company':'Example','title':'Backend Engineer','description':'Remote US, with international company travel.'})
        ai=SimpleNamespace(decide=AsyncMock(return_value=fit_result(**delta)))
        await matching.evaluate(store,ai,jid)
        assert store.job(jid)['status']==expected
        assert 'travel is acceptable' in json.dumps(ai.decide.call_args.args[2]['candidate_evidence'])


@pytest.mark.asyncio
async def test_omissions_remain_visible_without_review_or_score_penalty(store):
    store.set('profile',Profile(volume_mode=True,apply_with_missing_terms=True,auto_submit=True).model_dump())
    store.set('preferences',Preferences(paused=False,min_score=60).model_dump())
    jid,_=store.upsert_job({'company':'Example','title':'Backend Engineer'})
    ai=SimpleNamespace(decide=AsyncMock(return_value=fit_result(score=68,decision='review')))
    await matching.evaluate(store,ai,jid)
    job=store.job(jid)
    assert job['status']=='matched' and job['fit']['score']==68
    assert job['fit']['concerns'] and job['fit']['missing_facts']
    assert store.one("SELECT id FROM run WHERE kind='apply' AND job_id=? AND state='queued'",(jid,))
    assert not store.one("SELECT id FROM task WHERE kind='review' AND state='open'")


def test_review_panels_show_actual_gate_instead_of_informational_omissions(client):
    store=client.app.state.store
    store.set('profile',Profile(apply_with_missing_terms=True,volume_mode=True).model_dump())
    store.set('preferences',Preferences(min_score=60).model_dump())
    jid,_=store.upsert_job({'title':'Backend Engineer','company':'Example','status':'review'})
    result=fit_result(remote='unclear')
    store.update_job(jid,fit=result)
    store.task('review','Review this match',result['summary'],jid,details={'concerns':result['concerns']})
    detail=client.get('/api/jobs/'+jid).json()
    assert detail['review_blockers']==['Remote option unclear']
    assert detail['fit']['concerns']==result['concerns']
    task=next(t for t in client.get('/api/state').json()['tasks'] if t['job_id']==jid)
    assert task['details']['concerns']==detail['review_blockers']


def test_intake_queues_new_opportunities_but_never_existing_applications(client):
    store=client.app.state.store
    first=client.post('/api/jobs',json={'title':'Backend Engineer','company':'New'}).json()
    assert store.one("SELECT kind FROM run WHERE job_id=?",(first['id'],))['kind']=='evaluate'
    assert client.get('/api/jobs/'+first['id']).json()['workflow_group']=='scoring'
    assert client.post('/api/jobs/'+first['id']+'/approve').status_code==400
    applied=client.post('/api/jobs',json={'title':'Backend Engineer','company':'Already','status':'applied'}).json()
    assert not store.rows('SELECT * FROM run WHERE job_id=?',(applied['id'],))


def test_unconfirmed_does_not_ask_for_a_candidate_answer(client):
    store=client.app.state.store
    jid,_=store.upsert_job({'title':'Engineer','company':'Pending','status':'uncertain','submission_state':'pending'})
    store.task('submission_uncertain','Unconfirmed','No receipt',jid)
    result=client.get('/api/state').json()
    assert result['tasks'][0]['attention_group']=='agent'
    assert client.get('/api/jobs/'+jid).json()['workflow_group']=='unconfirmed'
    assert client.post('/api/jobs/'+jid+'/reconcile',json={'outcome':'not_received'}).status_code==400
    assert client.post('/api/jobs/'+jid+'/check-confirmation').status_code==200
    assert not store.rows("SELECT * FROM run WHERE kind='apply'")


def test_email_candidates_find_old_applications_without_dumping_all_jobs(store):
    match,_=store.upsert_job({'title':'Backend Engineer','company':'Example Corp','status':'applied'})
    for i in range(200): store.upsert_job({'title':'Backend Engineer','company':f'Unrelated {i}'})
    jobs,linked=knowledge.mail_jobs(store,{'thread_id':'t','sender':'careers@example.com','subject':'Example Corp: Application received','body':'Thanks for applying'})
    assert [j['id'] for j in jobs]==[match]


@pytest.mark.asyncio
async def test_pending_receipt_search_includes_only_employer_related_spam(store):
    store.set('profile',{'email':'candidate@example.com'});store.set('gmail_email','candidate@example.com');store.set('gmail_history','1')
    store.upsert_job({'company':'Example Corp','title':'Engineer','status':'uncertain','submission_state':'pending'})
    gmail=Gmail(store);calls=[]
    async def request(method,path,**kwargs):
        calls.append((path,kwargs))
        if path=='/history': data={'historyId':'2','history':[]}
        elif path=='/messages':
            assert 'in:anywhere' in kwargs['params']['q'] and '"Example Corp"' in kwargs['params']['q']
            data={'messages':[{'id':'receipt'}]}
        else: data={'threadId':'thread','internalDate':'1700000000000','labelIds':['SPAM'],'payload':{'headers':[{'name':'From','value':'careers@example.com'},{'name':'Subject','value':'Example Corp: Application received'}]}}
        return httpx.Response(200,json=data,request=httpx.Request(method,'https://gmail.googleapis.com'+path))
    gmail.request=request
    await gmail.sync()
    message=store.one('SELECT * FROM message')
    assert message['subject']=='Example Corp: Application received'
    assert json.loads(message['details'])['found_in_spam']
    assert len(calls)==3


@pytest.mark.asyncio
async def test_routes_retain_actual_model_prices_cache_and_failed_usage(store):
    store.secret('openai_key','test-only')
    store.set('preferences',Preferences(provider='api_only',model_api='gpt-6.1-terra',model_routes=models.recommended_routes()).model_dump())
    requests=[]
    def respond(request):
        body=json.loads(request.content);requests.append(body)
        if len(requests)==1:
            return httpx.Response(200,json={'status':'incomplete','incomplete_details':{'reason':'max_output_tokens'},'usage':{'input_tokens':100,'output_tokens':30}})
        return httpx.Response(200,json={'status':'completed','output':[{'content':[{'type':'output_text','text':'{"answer":"ok"}'}]}],'usage':{'input_tokens':100,'output_tokens':20,'input_tokens_details':{'cached_tokens':40},'output_tokens_details':{'reasoning_tokens':5}}})
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        assert await AI(store,client=http).decide('email','test',{},object_schema({'answer':STR}))=={'answer':'ok'}
    assert [r['model'] for r in requests]==['gpt-6-luna','gpt-6.1-terra']
    assert all(r['reasoning']['effort']=='low' for r in requests)
    rows=models.usage_summary(store)
    assert rows[0]['failures']==1 and rows[0]['model']=='gpt-6-luna'
    assert rows[1]['cached_tokens']==40 and rows[1]['reasoning_tokens']==5
    assert rows[1]['cost']==pytest.approx((60+40*.05+20*5)/1e6)
    assert models.estimate('unknown',100,20) is None


def test_review_flags_use_requirements_and_distinguish_conflicts():
    required=dict(kind='essential',status='unknown',requirement='3 or more years of Python',reason='Long explanation')
    conflict=dict(required,requirement='Certification',status='conflict')
    result=dict(eligibility=[required,dict(required,reason='Another explanation'),conflict,dict(required,kind='preferred')])
    assert matching.review_blockers(result,Profile().model_dump(),Preferences())==['3+ years of Python — no clear evidence','Certification — requirement not met']


def test_review_flags_combine_location_and_explain_limits():
    profile=Profile(apply_with_missing_terms=False).model_dump()
    fit=fit_result(remote='unclear',eligible_location='unclear',score=65)
    assert matching.review_blockers(fit,profile,Preferences(min_score=75))==[
        'Unclear if you can work remotely from your location',
        'Full-time status unclear','Work hours unclear','Fit score 65/100 (minimum 75)']


def test_review_flags_preserve_experience_requirements_and_original_evidence():
    requirement='Two or more years of systems engineering or equivalent experience'
    item=dict(kind='level',status='unknown',requirement=requirement,reason='No verified example')
    fit=dict(eligibility=[item])
    assert matching.review_blockers(fit,Profile().model_dump(),Preferences())==[
        '2+ years of systems engineering or equivalent experience — no clear evidence']
    assert item['requirement']==requirement

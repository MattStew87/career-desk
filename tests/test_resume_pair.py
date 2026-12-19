import io
from unittest.mock import AsyncMock

import pytest
from docx import Document
from fastapi.testclient import TestClient

from app import documents, knowledge, resume_policy, roles
from app.providers import AI
from app.api import create_app
from app.profile import readiness
from app.store import Store, now
from test_application import application_site, prepared_store, Planner


@pytest.fixture
def pair(tmp_path):
    store=Store(tmp_path/'workspace')
    store.set('profile',{'email':'jobs@example.com'})
    doc=Document();doc.add_paragraph('Candidate');doc.add_paragraph('jobs@example.com')
    doc.add_paragraph('Built an MCP server and reusable agent workflows.')
    b=io.BytesIO();doc.save(b)
    source=documents.add_document(store,'Old.docx',b.getvalue())
    old=documents.create_pdf(store,source['id']);documents.approve_resume(store,old['id'])
    ai=documents.add_document(store,'Resume.pdf',(store.root/old['path']).read_bytes())
    doc.paragraphs[-1].text='Built Solana transaction parsers and SQL analytics pipelines.'
    b=io.BytesIO();doc.save(b)
    base=documents.add_document(store,'Base.docx',b.getvalue())
    pdf=documents.create_pdf(store,base['id'])
    general=documents.add_document(store,'Resume_v2.pdf',(store.root/pdf['path']).read_bytes())
    return store,ai,general,old


@pytest.mark.parametrize('title,description,expected',[
    ('AI Engineer','',True),('AI Operations Engineer - NAMER','',True),
    ('AI Data Engineer','',True),('Backend Engineer, AI','',True),
    ('Forward Deployed Engineer','Build AI agents and integrate internal systems.',True),
    ('Internal Tools Engineer','Develop and deploy solutions using LLMs for teams.',True),
    ('Software Engineer','<p>Build and maintain AI-powered workflows.</p>',True),
    ('Data Engineer','We are an AI company. Build SQL ingestion pipelines.',False),
    ('Backend Engineer','We build an AI platform. Own database reliability and API performance.',False),
    ('Software Engineer','Use AI coding tools to write backend APIs.',False),
    ('DevOps Engineer','AI tools are available. Build cloud infrastructure.',False),
])
def test_routes_by_role_responsibilities_not_company(title,description,expected):
    assert roles.is_ai_role({'title':title,'description':description,'company':'AI Labs'}) is expected


def test_pair_routes_exact_pdfs_without_model_or_conversion_preserves_history(pair,monkeypatch):
    store,ai,general,old=pair
    protected=[]
    for state in ('pending','confirmed','confirmed_manual'):
        jid,_=store.upsert_job({'company':state,'title':'AI Engineer','submission_state':state,'document_id':old['id']})
        store.execute('INSERT INTO job_document VALUES(?,?,?,?,?,?)',(jid,old['id'],old['parent_id'],'approved','[]',now()))
        protected.append(jid)
    resume_policy.configure(store,ai['id'],general['id'])
    assert not store.get('resume_families')
    assert len(store.rows("SELECT id FROM document WHERE purpose='resume' AND deleted_at IS NULL"))==2
    assert documents.approved_resume(store,'jobs@example.com')['id']==ai['id']
    assert documents.approved_resume(store,'jobs@example.com','docx') is None
    assert next(r for r in readiness(store) if r['section']=='resume')['ok']
    decide=AsyncMock(side_effect=AssertionError('No model call allowed'))
    monkeypatch.setattr(AI,'decide',decide)
    def no_render(*args): raise AssertionError('Do not regenerate the uploaded PDFs')
    monkeypatch.setattr(documents,'to_pdf',no_render)
    for title,expected in [('AI Engineer',ai),('AI Data Engineer',ai),('Software Engineer',general),('Data Engineer',general)]:
        jid,_=store.upsert_job({'title':title,'company':title})
        documents.refresh_application_resume(store,jid)
        chosen=store.one('SELECT * FROM job_document WHERE job_id=?',(jid,))
        assert chosen['document_id']==expected['id'] and chosen['state']=='original'
        assert store.job(jid)['document_id']==expected['id']
        assert (store.root/expected['path']).read_bytes().startswith(b'%PDF')
    for jid in protected:
        documents.refresh_application_resume(store,jid)
        assert store.job(jid)['document_id']==old['id']
        assert store.one('SELECT document_id FROM job_document WHERE job_id=?',(jid,))['document_id']==old['id']
    assert (store.root/old['path']).is_file()
    assert not decide.called
    facts=' '.join(f['text'] for f in knowledge.index(store))
    assert 'MCP server' in facts and 'Solana transaction parsers' in facts
    with pytest.raises(ValueError,match='Replace'): documents.delete_document(store,ai['id'])


def test_invalid_pair_and_missing_file_fail_closed(pair):
    store,ai,general,old=pair
    with pytest.raises(ValueError): resume_policy.configure(store,ai['id'],'missing')
    assert documents.approved_resume(store,'jobs@example.com')['id']==old['id']
    resume_policy.configure(store,ai['id'],general['id'])
    (store.root/general['path']).unlink()
    with pytest.raises(ValueError,match='missing'):resume_policy.selected(store,{'title':'Data Engineer'})
    assert not next(r for r in readiness(store) if r['section']=='resume')['ok']
    assert [r['id'] for r in knowledge.approved_resumes(store,'jobs@example.com')]==[ai['id']]


def test_api_replaces_only_one_slot_and_preserves_pause_and_drain(pair):
    store,ai,general,old=pair
    resume_policy.configure(store,ai['id'],general['id'])
    store.set('preferences',{'paused':True});store.set('application_drain',{'enabled':True,'completed_at':123})
    store.set('profile',{**store.get('profile'),'background':'Private historical field'})
    jid,_=store.upsert_job({'company':'Example','title':'AI Engineer'})
    resume_policy.assign(store,jid)
    with TestClient(create_app(store.root,run_worker=False,bootstrap=False)) as client:
        auth=client.post('/api/auth/register',json={'password':'resume-policy-password'})
        client.headers['X-Career-CSRF']=auth.json()['csrf']
        payload=(store.root/ai['path']).read_bytes()
        response=client.post('/api/resumes/ai',files={'file':('Updated.pdf',payload)})
        assert response.status_code==200,response.text
        new=response.json()['id']
        assert store.get('resume_pair')=={'ai':new,'general':general['id']}
        assert store.job(jid)['document_id']==new
        assert client.get('/api/documents/'+ai['id']).content==payload
        state=client.get('/api/state').json()
        assert len(state['documents'])==2 and 'resume_families' not in state
        assert not {'tailor_resume','background'} & state['profile'].keys()
        assert client.post('/api/jobs/'+jid+'/resume-document',json={'choice':'variant'}).status_code==404
        assert client.put('/api/profile',json={**state['profile'],'name':'Candidate','tailor_resume':True,'background':'New text'}).status_code==200
        assert store.get('profile')['background']=='Private historical field'
        assert store.get('profile')['name']=='Candidate'
        assert 'tailor_resume' not in store.get('profile')
        assert state['preferences']['paused'] and state['application_drain']['completed_at']==123
        assert client.delete('/api/documents/'+new).status_code==400
        assert client.post('/api/documents/'+old['id']+'/approve').status_code==400
        assert client.post('/api/resumes/general',files={'file':('Wrong.docx',b'bad')}).status_code==400
        assert client.post('/api/resumes/general',files={'file':('Broken.pdf',b'bad')}).status_code==400
        run=store.enqueue('apply',jid);store.execute("UPDATE run SET state='running' WHERE id=?",(run,))
        assert client.post('/api/resumes/general',files={'file':('New.pdf',payload)}).status_code==400
        assert store.get('resume_pair')['general']==general['id']


@pytest.mark.asyncio
@pytest.mark.parametrize('title,slot',[('AI Engineer','ai'),('Data Engineer','general')])
async def test_real_application_uploads_exact_selected_pdf(tmp_path,application_site,title,slot):
    from app.browser import BrowserRunner
    from app.mail import Gmail
    url,handler=application_site
    store,jid,_=prepared_store(tmp_path,url)
    original=documents.approved_resume(store,'candidate@example.com')
    # Distinct valid PDF files, with a trailing PDF comment for identity checks.
    content=(store.root/original['path']).read_bytes()
    ai=documents.add_document(store,'Resume.pdf',content+b'\n% AI resume\n')
    general=documents.add_document(store,'Resume_v2.pdf',content+b'\n% General resume\n')
    resume_policy.configure(store,ai['id'],general['id'])
    store.update_job(jid,title=title)
    browser=BrowserRunner(store,Planner(),Gmail(store),allow_local=True)
    try:
        documents.refresh_application_resume(store,jid)
        await browser.run(jid)
        selected={'ai':ai,'general':general}[slot]
        assert store.job(jid)['submission_state']=='confirmed'
        assert store.job(jid)['document_id']==selected['id']
        assert len(handler.submissions)==1
        assert (store.root/selected['path']).read_bytes() in handler.submissions[0]
    finally: await browser.close()


def test_retired_settings_removed_without_changing_files_history_or_run_controls(pair):
    import sqlite3
    from app import models
    from app.profile import Profile
    store,ai,general,old=pair
    resume_policy.configure(store,ai['id'],general['id'])
    store.set('profile',{**store.get('profile'),'tailor_resume':True})
    store.set('tailor_resume',True)
    store.set('resume_families',[{'pdf':old['id']}])
    store.set('preferences',{'paused':True,'model_routes':{'writing':{'codex':'test-model','effort':'low'}}})
    store.set('application_drain',{'enabled':True,'completed_at':123})
    jid,_=store.upsert_job({'company':'Historical','title':'AI Engineer','submission_state':'confirmed','document_id':old['id']})
    store.execute('INSERT INTO job_document VALUES(?,?,?,?,?,?)',(jid,old['id'],old['parent_id'],'approved','[{"before":"Old","after":"Used"}]',now()))
    before={table:store.rows('SELECT * FROM '+table) for table in ('document','job','job_document','event','run')}
    files={d['path']:(store.root/d['path']).read_bytes() for d in before['document']}
    preferences=store.get('preferences');drain=store.get('application_drain')
    reopened=Store(store.root)
    assert 'tailor_resume' not in reopened.get('profile')
    assert reopened.get('tailor_resume') is None and reopened.get('resume_families') is None
    assert reopened.get('preferences')==preferences and reopened.get('application_drain')==drain
    assert reopened.get('resume_pair')=={'ai':ai['id'],'general':general['id']}
    assert all(reopened.rows('SELECT * FROM '+table)==rows for table,rows in before.items())
    assert all((store.root/path).read_bytes()==content for path,content in files.items())
    backups=list((store.root/'backups').glob('*.sqlite3'))
    assert backups
    with sqlite3.connect(backups[-1]) as con:
        assert con.execute("SELECT 1 FROM setting WHERE key='resume_families'").fetchone()
    assert 'tailor_resume' not in Profile.model_fields
    assert not {'resume','resume_check'} & (models.PURPOSE_GROUP.keys() | models.LIMITS.keys() | models.CHECKS)
    count=len(backups)
    Store(store.root)
    assert len(list((store.root/'backups').glob('*.sqlite3')))==count

def test_search_and_cached_resolution_use_only_current_evidence(pair):
    store,ai,general,old=pair
    store.set('profile',{**store.get('profile'),'background':'Built obsolete Perl systems.'})
    store.execute('UPDATE document SET text=? WHERE id=?',('Built obsolete Ruby systems.',old['id']))
    shared='Built shared infrastructure using Terraform.'
    for doc in (ai,general):
        store.execute('UPDATE document SET text=text||? WHERE id=?',('\n\n'+shared,doc['id']))
    resume_policy.configure(store,ai['id'],general['id'])
    application_answers={
        'Perl work':{'value':'Built obsolete Perl systems.','sources':['profile:background:0']},
        'Ruby work':{'value':'Built obsolete Ruby systems.','sources':[f'resume:{old["id"]}:0']},
    }
    result=knowledge.search(store,'MCP server Solana parsers Terraform Perl Ruby',application_answers=application_answers)
    evidence=result['evidence']
    sources={fact['source'].split(':')[1] for fact in evidence if fact['source'].startswith('resume:')}
    assert sources=={ai['id'],general['id']}
    text=' '.join(fact['text'] for fact in evidence)
    assert text.count(shared)==1 and 'obsolete' not in text

    key='question_resolution:job'
    for source in ('profile:background:0',f'resume:{old["id"]}:0',f'resume:{general["id"]}:0','answer:confirmed'):
        saved={'question':'Describe your work','answer':'Example','sources':[source]}
        store.set(key,saved)
        expected=saved if general['id'] in source or source.startswith('answer:') else None
        assert knowledge.question_resolution(store,'job')==expected
        assert store.get(key)==saved


@pytest.mark.asyncio
async def test_matching_networking_and_cover_letter_receive_current_evidence(pair):
    from app import matching, networking_score
    from app.browser import BrowserRunner
    from app.mail import Gmail

    store,ai,general,old=pair
    store.set('profile',{**store.get('profile'),'background':'Built obsolete Perl systems.'})
    resume_policy.configure(store,ai['id'],general['id'])
    jid,_=store.upsert_job({'company':'Example','title':'Software Engineer',
        'description':'Build MCP servers and Solana transaction parsers.'})
    store.update_job(jid,document_id=old['id'],fit={'summary':'Obsolete grade from Perl history'})
    previous=documents.letter(store,jid,'Obsolete letter based on Perl history.')

    class Captured(Exception):
        pass

    async def decide(purpose,prompt,context,schema,job_id):
        payload=str(context)
        assert 'MCP server' in payload and 'Solana transaction parsers' in payload
        assert 'obsolete' not in payload.casefold() and 'background' not in payload
        if purpose=='cover_letter':
            assert 'resume' not in context
            return {'text':'I built an MCP server and Solana transaction parsers.','missing_facts':[]}
        raise Captured

    planner=AsyncMock()
    planner.decide.side_effect=decide
    for evaluate in (matching.evaluate,networking_score.backfill):
        with pytest.raises(Captured):
            await evaluate(store,planner,jid)
    browser=BrowserRunner(store,planner,Gmail(store))
    current=await browser.cover_letter(jid)
    assert current['id']!=previous['id']
    assert (store.root/previous['path']).is_file()
    planner.decide.reset_mock()
    assert (await browser.cover_letter(jid))['id']==current['id']
    assert not planner.decide.called
    await browser.close()

import io
import sqlite3

import pytest
from docx import Document
from fastapi.testclient import TestClient

from app.api import create_app
from app.documents import refresh_application_resume
from app.store import Store,now


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(tmp_path/'workspace',run_worker=False,bootstrap=False)) as client:
        login=client.post('/api/auth/register',json={'password':'resume-test-password'})
        client.headers['X-Career-CSRF']=login.json()['csrf']
        client.app.state.store.set('profile',{'email':'jobs@example.com'})
        yield client


def upload(client,name='Resume.docx',email='jobs@example.com'):
    doc=Document();doc.add_paragraph('Example Candidate');doc.add_paragraph(email)
    doc.add_paragraph('Built database services and reviewed query performance.')
    content=io.BytesIO();doc.save(content)
    response=client.post('/api/documents',files={'file':(name,content.getvalue())})
    assert response.status_code==200,response.text
    return response.json()['id']


def pair(client,name='Resume.docx',email='jobs@example.com'):
    did=upload(client,name,email)
    response=client.post('/api/documents/'+did+'/create-pdf')
    assert response.status_code==200,response.text
    return did,response.json()['id']


def test_only_docx_uploads_and_pdf_approval_selects_one_pair(client):
    assert client.post('/api/documents',files={'file':('Resume.pdf',b'%PDF-test')}).status_code==400
    first=pair(client)
    assert client.post('/api/documents/'+first[0]+'/approve').status_code==400
    assert client.post('/api/documents/'+first[1]+'/approve').status_code==200
    assert {d['id'] for d in client.get('/api/state').json()['documents'] if d['approved']}==set(first)
    second=pair(client,'Updated.docx')
    assert client.post('/api/documents/'+second[1]+'/approve').status_code==200
    state=client.get('/api/state').json()
    assert {d['id'] for d in state['documents'] if d['approved']}==set(second)
    assert next(r for r in state['readiness'] if r['section']=='resume')['ok']
    assert client.post('/api/documents/'+second[0]+'/create-pdf').json()['id']==second[1]
    assert len(client.get('/api/state').json()['documents'])==4
    assert client.post('/api/documents/'+second[0]+'/replace-email').status_code==404


def test_delete_docx_removes_its_pdfs_but_preserves_other_pair(client):
    main=pair(client,'Main.docx');extra=pair(client,'Original.docx')
    assert client.post('/api/documents/'+main[1]+'/approve').status_code==200
    store=client.app.state.store
    paths=[store.root/store.one('SELECT path FROM document WHERE id=?',(did,))['path'] for did in extra]
    response=client.delete('/api/documents/'+extra[0])
    assert response.status_code==200 and not response.json()['retained_for_history']
    assert all(not p.exists() for p in paths)
    assert {d['id'] for d in client.get('/api/state').json()['documents']}==set(main)
    assert all(d['approved'] for d in client.get('/api/state').json()['documents'])
    assert client.delete('/api/documents/'+main[0]).status_code==200
    state=client.get('/api/state').json()
    assert not state['documents']
    assert not next(r for r in state['readiness'] if r['section']=='resume')['ok']


def test_removing_used_pair_preserves_downloads_and_application_history(client):
    main=pair(client)
    assert client.post('/api/documents/'+main[1]+'/approve').status_code==200
    store=client.app.state.store
    jid,_=store.upsert_job({'company':'Example','title':'Engineer','status':'applied','document_id':main[1]})
    snapshots={did:client.get('/api/documents/'+did).content for did in main}
    response=client.delete('/api/documents/'+main[0])
    assert response.status_code==200 and response.json()['retained_for_history']
    assert not client.get('/api/state').json()['documents']
    assert store.job(jid)['document_id']==main[1]
    for did in main:
        assert client.get('/api/documents/'+did).content==snapshots[did]
        assert client.post('/api/documents/'+did+'/approve').status_code==404
    assert store.one('SELECT parent_id FROM document WHERE id=?',(main[1],))['parent_id']==main[0]


def test_wrong_email_and_orphan_pdf_cannot_replace_main_pair(client):
    main=pair(client)
    assert client.post('/api/documents/'+main[1]+'/approve').status_code==200
    wrong=pair(client,'Wrong.docx','wrong@example.com')
    assert client.post('/api/documents/'+wrong[1]+'/approve').status_code==400
    store=client.app.state.store
    store.execute('UPDATE document SET parent_id=NULL WHERE id=?',(wrong[1],))
    assert client.post('/api/documents/'+wrong[1]+'/approve').status_code==400
    assert {d['id'] for d in client.get('/api/state').json()['documents'] if d['approved']}==set(main)


def test_updated_main_resume_replaces_only_unsubmitted_old_selections(client):
    previous=pair(client,'Previous.docx')
    assert client.post('/api/documents/'+previous[1]+'/approve').status_code==200
    store=client.app.state.store
    pending,_=store.upsert_job({'company':'Pending','title':'Engineer','status':'needs_you'})
    submitted,_=store.upsert_job({'company':'Submitted','title':'Engineer','status':'applied','submission_state':'confirmed'})
    for jid in (pending,submitted):
        store.execute('INSERT INTO job_document VALUES(?,?,?,?,?,?)',(jid,previous[1],previous[0],'approved','[]',now()))
    tid=store.task('resume_review','Old variant','Review old resume',pending)
    current=pair(client,'Updated.docx')
    assert client.post('/api/documents/'+current[1]+'/approve').status_code==200
    for jid in (pending,submitted): refresh_application_resume(store,jid)
    selected=store.one('SELECT * FROM job_document WHERE job_id=?',(pending,))
    assert (selected['document_id'],selected['source_id'],selected['state'])==(current[1],current[0],'original')
    assert store.one('SELECT state FROM task WHERE id=?',(tid,))['state']=='done'
    assert store.one('SELECT document_id FROM job_document WHERE job_id=?',(submitted,))['document_id']==previous[1]


def test_document_schema_upgrade_preserves_existing_rows(tmp_path):
    root=tmp_path/'legacy';root.mkdir()
    with sqlite3.connect(root/'career.sqlite3') as con:
        con.execute("CREATE TABLE document(id TEXT PRIMARY KEY,name TEXT,kind TEXT,path TEXT,text TEXT,sha256 TEXT,created_at REAL,email TEXT,approved INTEGER DEFAULT 0,parent_id TEXT,purpose TEXT NOT NULL DEFAULT 'resume')")
        con.execute("INSERT INTO document VALUES ('existing','Resume.docx','docx','documents/existing.docx','Existing text','hash',1,'jobs@example.com',1,NULL,'resume')")
    store=Store(root)
    row=store.one('SELECT * FROM document')
    assert row['id']=='existing' and row['approved']==1 and row['deleted_at'] is None

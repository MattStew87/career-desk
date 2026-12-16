"""Compact dashboard reads preserve detail records and avoid per-person queries."""
import json
from test_core import client
from app import networking as n


def test_job_summary_preserves_groups_order_scores_and_search(client):
    s=client.app.state.store
    ids=[]
    for i in range(6):
        jid,_=s.upsert_job({'company':'Example','title':f'Engineer {i}','status':'review','description':'Full original description. '*1000,'notes':f'private note {i}'})
        s.update_job(jid,fit={'score':70+i,'networking':{'score':80+i,'reason':'Detailed reason'}},answers={'Q':{'answer':'Original answer'}})
        ids.append(jid)
    for params in ({},{'sort':'score'},{'group':'review'},{'q':'private note 2'}):
        full=client.get('/api/jobs',params=params).json()
        summary=client.get('/api/jobs',params={**params,'view':'summary'}).json()
        assert [j['id'] for j in full]==[j['id'] for j in summary]
        for a,b in zip(full,summary):
            assert b['workflow_group']==a['workflow_group']
            assert b['fit']['score']==a['fit']['score']
            assert b['fit']['networking']['score']==a['fit']['networking']['score']
            assert not {'description','answers','notes'} & b.keys()
        assert len(json.dumps(summary))<len(json.dumps(full))/10
    detail=client.get('/api/jobs/'+ids[2]).json()
    assert detail['notes']=='private note 2'
    assert detail['description']=='Full original description. '*1000
    assert 'Original answer' in json.dumps(detail['answers'])
    choices=client.get('/api/jobs?view=choices').json()
    assert len(choices)==6 and set(choices[0])=={'id','company','title'}
    response=client.get('/api/jobs?view=summary',headers={'Accept-Encoding':'gzip'})
    assert response.headers['content-encoding']=='gzip'


def test_people_reads_constant_queries_and_keep_notes_and_sources(client,monkeypatch):
    s=client.app.state.store
    jid,_=s.upsert_job({'company':'Example','title':'Engineer'})
    source=[{'url':'https://example.com/team','quote':'Complete source evidence. '*300}]
    pids=[n.add_person(s,{'name':f'Person {i}','url':f'https://example.com/people/{i}','sources':source},job_id=jid)[0] for i in range(30)]
    s.execute('UPDATE person SET notes=? WHERE id=?',('Saved referral and conversation',pids[0]))
    calls=[];original=s.rows
    def rows(sql,*args,**kw):
        calls.append(sql)
        return original(sql,*args,**kw)
    monkeypatch.setattr(s,'rows',rows)
    people=n.people(s,compact=True)
    assert len(people)==30 and len(calls)==2
    assert all(p['jobs'][0]['id']==jid for p in people)
    assert not {'notes','sources','draft'} & people[0].keys()
    calls.clear()
    detail=client.get('/api/people/'+pids[0]).json()
    assert len(calls)==4 # Includes the authenticated session lookup.
    assert detail['notes']=='Saved referral and conversation' and detail['sources']==source
    assert detail['jobs'][0]['id']==jid


def test_server_pages_cover_all_rows_in_stable_order_and_keep_filters(client):
    s=client.app.state.store
    for i in range(123):
        s.upsert_job({'company':'Example','title':f'Engineer {i:03}','status':'review','notes':'special' if i%2 else '', 'fit':json.dumps({'score':80})})
    full=client.get('/api/jobs?view=summary').json()
    pages=[client.get('/api/jobs',params={'view':'summary','paged':True,'limit':50,'offset':n}).json() for n in (0,50,100)]
    assert [j['id'] for p in pages for j in p['items']]==[j['id'] for j in full]
    assert [len(p['items']) for p in pages]==[50,50,23]
    assert [p['has_more'] for p in pages]==[True,True,False]
    assert all(p['total']==123 for p in pages)
    filtered=client.get('/api/jobs?paged=true&q=special&group=review&sort=score').json()
    assert filtered['total']==61 and len(filtered['items'])==50
    assert client.get('/api/jobs?paged=true&offset=999').json()['items']==[]
    assert client.get('/api/jobs?paged=true&limit=10000').status_code==400
    for index in ('jobs_page_newest','jobs_page_score'):
        assert s.one('SELECT name FROM sqlite_master WHERE type="index" AND name=?',(index,))


def test_state_scopes_omit_heavy_data_but_keep_settings_and_messages(client):
    s=client.app.state.store
    s.set('company_board_checks',{'Example':{'reason':'Evidence '*10000}})
    s.task('interview','Call','Full call detail',details={'message_id':'receipt'})
    full=client.get('/api/state').json()
    today=client.get('/api/state?scope=today').json()
    assert not today['company_board_checks'] and today['groups']==full['groups']
    assert 'body' not in today['tasks'][0]
    assert len(json.dumps(full))>5*len(json.dumps(today))
    assert not client.get('/api/state?scope=settings/sources').json()['company_board_checks']
    assert full['company_board_checks']==s.get('company_board_checks')
    assert client.get('/api/state?scope=messages').json()['tasks'][0]['details']['message_id']=='receipt'


def test_search_is_literal_and_read_snapshots_release_on_errors(client):
    import pytest
    s=client.app.state.store
    s.upsert_job({'company':'Example','title':'Engineer 100%_match'})
    s.upsert_job({'company':'Example','title':'Engineer ordinary'})
    assert client.get('/api/jobs?paged=true&q=%25_').json()['total']==1
    with pytest.raises(RuntimeError):
        with s.read_snapshot():
            assert len(s.rows('SELECT id FROM job'))==2
            raise RuntimeError('interrupted read')
    assert s._read_connection.get() is None
    s.set('after_snapshot',True)
    assert s.get('after_snapshot') is True
    plan=s.rows('EXPLAIN QUERY PLAN SELECT id FROM job WHERE archived=0 ORDER BY coalesce(applied_at,created_at) DESC,created_at DESC,id LIMIT 50')
    assert any('jobs_page_newest' in r['detail'] for r in plan)
    assert not any('TEMP B-TREE' in r['detail'] for r in plan)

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

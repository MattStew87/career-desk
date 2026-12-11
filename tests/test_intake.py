from unittest.mock import AsyncMock

from test_core import client


def draft(**changes):
    return {'title':'Backend Engineer','company':'Example','url':'','description':'','location':'','salary_min':None,'salary_max':None,'currency':'USD','salary_period':'year','status':'saved','applied_date':'','notes':'',**changes}


def test_conversation_asks_for_missing_details_then_previews_without_saving(client):
    ai=client.app.state.ai
    ai.decide=AsyncMock(side_effect=[{'job':draft(company=''),'question':''},{'job':draft(salary_min=120000,salary_max=140000,location='Remote'),'question':''}])
    messages=[{'role':'user','text':'A backend engineering role, remote, $120k–140k.'}]
    first=client.post('/api/jobs/intake',json={'messages':messages}).json()
    assert not first['ready'] and 'employer' in first['question']
    messages += [{'role':'assistant','text':first['question']},{'role':'user','text':'Example'}]
    second=client.post('/api/jobs/intake',json={'messages':messages,'draft':first['job']}).json()
    assert second['ready'] and second['job']['company']=='Example' and second['job']['salary_min']==120000
    assert not client.app.state.store.rows('SELECT * FROM job')
    assert not client.app.state.store.rows('SELECT * FROM run')
    saved=client.post('/api/jobs',json=second['job'])
    assert saved.status_code==200
    assert client.get('/api/jobs/'+saved.json()['id']).json()['status']=='saved'


def test_intake_reads_supplied_link_but_does_not_accept_invented_urls(client,monkeypatch):
    reader=AsyncMock(return_value={'title':'Backend Engineer','company':'Example','url':'https://example.com/job','description':'Build services'})
    monkeypatch.setattr('app.intake.discovery.import_url',reader)
    ai=client.app.state.ai
    ai.decide=AsyncMock(return_value={'job':draft(url='https://example.com/job'),'question':''})
    response=client.post('/api/jobs/intake',json={'messages':[{'role':'user','text':'https://example.com/job'}]})
    assert response.status_code==200
    assert ai.decide.call_args.args[2]['posting']['description']=='Build services'
    ai.decide.return_value={'job':draft(url='https://invented.example/job'),'question':''}
    assert client.post('/api/jobs/intake',json={'messages':[{'role':'user','text':'An engineer role at Example'}]}).status_code==400


def test_intake_cannot_mark_a_job_in_an_agent_only_state(client):
    client.app.state.ai.decide=AsyncMock(return_value={'job':draft(status='applying'),'question':''})
    assert client.post('/api/jobs/intake',json={'messages':[{'role':'user','text':'Engineer at Example'}]}).status_code==400

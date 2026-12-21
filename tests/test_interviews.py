from test_core import client


def test_interviews_partition_applied_and_keep_assessments_offers(client):
 s=client.app.state.store
 ids={}
 for status in ('applied','interview','assessment','offer'):
  ids[status]=s.upsert_job({'title':status+' role','company':'Example','status':status})[0]
 interviews=client.get('/api/jobs?group=interviews&view=summary').json()
 assert [j['id'] for j in interviews]==[ids['interview']]
 assert interviews[0]['interview_stage']=='needs_scheduling'
 applied=client.get('/api/jobs?group=applied').json()
 assert {j['id'] for j in applied}=={ids[x] for x in ('applied','assessment','offer')}
 groups=client.get('/api/state?scope=applications').json()['groups']
 assert next(g['count'] for g in groups if g['name']=='interviews' and not g['archived'])==1


def test_interview_stage_persists_filters_and_preserves_submission(client):
 s=client.app.state.store
 jid,_=s.upsert_job({'title':'Founding Engineer','company':'Example','status':'interview',
  'requirements':{'posting':{'posting_id':'example'},'other':'keep'}})
 original=s.job(jid)
 for stage in ('scheduled','awaiting_outcome','needs_scheduling'):
  response=client.put(f'/api/jobs/{jid}/interview',json={'stage':stage})
  assert response.status_code==200,response.text
  detail=client.get(f'/api/jobs/{jid}').json()
  assert detail['interview_stage']==stage
  assert detail['requirements']['posting']['posting_id']=='example'
  assert detail['requirements']['other']=='keep'
  assert detail['submission_state']==original['submission_state']
  assert detail['applied_at']==original['applied_at']
  assert len(client.get('/api/jobs',params={'group':'interviews','interview_stage':stage}).json())==1
 assert not s.rows('SELECT * FROM run')
 assert client.put(f'/api/jobs/{jid}/interview',json={'stage':'offer'}).status_code==400
 other,_=s.upsert_job({'title':'Other','company':'Example'})
 assert client.put(f'/api/jobs/{other}/interview',json={'stage':'scheduled'}).status_code==400


def test_malformed_legacy_stage_defaults_consistently(client):
 s=client.app.state.store
 for metadata in ('legacy', {'stage':'invalid'}):
  jid,_=s.upsert_job({'title':'Interview','company':'Example','status':'interview','requirements':{'interview':metadata}})
  assert client.get(f'/api/jobs/{jid}').json()['interview_stage']=='needs_scheduling'
  assert jid in {j['id'] for j in client.get('/api/jobs?group=interviews&interview_stage=needs_scheduling&view=summary').json()}
  assert client.put(f'/api/jobs/{jid}/interview',json={'stage':'scheduled'}).status_code==200

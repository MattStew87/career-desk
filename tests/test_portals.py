from app import portals,networking
from app.store import now
from test_core import client,store


def test_portal_checks_are_explicit_and_reminders_are_one_group(client):
 s=client.app.state.store
 ids=[]
 for company in ['Alpha','Beta']:
  r=client.post('/api/portals',json={'company':company,'url':'https://'+company.lower()+'.example/candidate'})
  assert r.status_code==200;ids.append(r.json()['id'])
 assert len(s.rows("SELECT id FROM task WHERE kind='portal' AND state='open'"))==1
 assert all(p['last_checked'] is None and p['due'] for p in client.get('/api/portals').json())
 # Listing or opening a link does not count as checking its contents.
 assert client.get('/api/portals').json()[0]['last_checked'] is None
 for pid in ids:assert client.post('/api/portals/'+pid+'/checked').status_code==200
 assert not s.rows("SELECT id FROM task WHERE kind='portal' AND state='open'")
 assert all(not p['due'] and p['last_checked'] for p in client.get('/api/portals').json())
 future=now()+86401
 from unittest.mock import patch
 with patch('app.portals.now',return_value=future):
  portals.schedule(s);portals.schedule(s)
 assert len(s.rows("SELECT id FROM task WHERE kind='portal' AND state='open'"))==1
 for pid in ids:assert client.delete('/api/portals/'+pid).status_code==200
 assert not client.get('/api/portals').json()
 assert not s.rows("SELECT id FROM task WHERE kind='portal' AND state='open'")


def test_invalid_and_job_posting_links_are_not_portals(client):
 for url in ['http://example.com/portal','https://localhost/portal','https://127.0.0.1/portal','javascript:alert(1)','https://job-boards.greenhouse.io/acme/jobs/123','https://jobs.ashbyhq.com/acme/ce3d5a59-fb8c-482b-bc3f-60e44576c5e0/application']:
  assert client.post('/api/portals',json={'company':'Example','url':url}).status_code==400


def test_contact_action_requires_qualified_score_and_real_contacts(store):
 jid,_=store.upsert_job({'company':'Example','title':'Engineer','status':'matched'})
 store.update_job(jid,fit={'decision':'match','networking':{'score':85}})
 assert not networking.job_info(store,jid)['can_view_contacts']
 networking.add_person(store,{'name':'Contact','url':'https://example.com/contact'},job_id=jid)
 assert networking.job_info(store,jid)['can_view_contacts']
 for fit in [{'decision':'match','networking':{'score':60}}, {'decision':'skip','networking':{'score':90}}, {'decision':'match','networking':{'score':90,'essential_gap':True}}]:
  store.update_job(jid,fit=fit)
  assert not networking.job_info(store,jid)['can_view_contacts']


def test_greenhouse_portal_is_added_once_without_claiming_a_check(store):
 store.upsert_job({'company':'Fixture','title':'Engineer','source':'greenhouse:fixture','submission_state':'confirmed'})
 portals.schedule(store);portals.schedule(store)
 rows=store.rows('SELECT * FROM employer_portal')
 assert len(rows)==1 and rows[0]['url']=='https://my.greenhouse.com' and rows[0]['last_checked'] is None
 store.execute('DELETE FROM employer_portal')
 portals.schedule(store)
 assert not store.rows('SELECT * FROM employer_portal')  # Respect explicit removal.

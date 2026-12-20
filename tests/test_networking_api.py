from unittest.mock import AsyncMock
from fastapi.testclient import TestClient
import pytest
from app.api import create_app
from app import networking as n

@pytest.fixture
def client(tmp_path):
 app=create_app(tmp_path,run_worker=False,bootstrap=False)
 app.state.store.set('networking_installed',True)
 with TestClient(app) as c:
  assert c.get('/api/research').status_code==401
  response=c.post('/api/auth/register',json={'password':'networking-test-secret'})
  c.headers['X-Career-CSRF']=response.json()['csrf'];yield c

def test_people_and_local_progress_never_release_application(client):
 s=client.app.state.store
 jid,_=s.upsert_job({'company':'Example','title':'AI Engineer','status':'matched'})
 s.update_job(jid,fit={'decision':'match','score':90,'networking':{'score':85,'essential_gap':False}});n.ensure(s,jid)
 response=client.post('/api/people',json={'name':'Ada','url':'https://www.linkedin.com/in/ada','job_id':jid})
 assert response.status_code==200
 pid=response.json()['id']
 assert client.patch('/api/people/'+pid,json={'status':'referral','notes':'Talked today'}).status_code==200
 assert not n.ensure(s,jid)
 assert len(client.get('/api/people?group=jobs').json())==1
 assert client.get('/api/people?group=general').status_code==400
 assert client.post('/api/research/general/run').status_code in (404,405)
 assert client.post('/api/people/'+pid+'/referral',json={'job_id':jid,'text':'Ada confirmed referral submission'}).status_code==200
 assert not n.ensure(s,jid)
 assert client.post('/api/jobs/'+jid+'/networking/release').status_code==200
 assert n.ensure(s,jid)
 assert client.patch('/api/people/'+pid,json={'send':True}).status_code==400

def test_job_contact_reminder_and_history_survive_stage_changes(client,monkeypatch):
 from app.proactive import conversations
 s=client.app.state.store
 jid,_=s.upsert_job({'company':'Example','title':'Engineer','status':'matched'})
 s.update_job(jid,fit={'decision':'match','networking':{'score':85}})
 pid=client.post('/api/people',json={'name':'Ada','url':'https://example.org/ada','job_id':jid}).json()['id']
 endpoint='/api/people/'+pid
 clock=100
 monkeypatch.setattr(conversations,'now',lambda:clock)
 def mark(status,code=200):
  assert client.patch(endpoint,json={'status':status}).status_code==code
  return client.get(endpoint).json()
 assert mark('skipped')['status']=='skipped'
 assert mark('ready')['status']=='ready'
 due=clock+7*86400
 assert mark('contacted')['due_at']==due
 assert client.get('/api/people').json()[0]['due_at']==due
 mark('followed_up',400)
 clock=due
 assert mark('followed_up')['due_at'] is None
 assert mark('followed_up',400)['status']=='contacted'
 assert mark('contacted')['due_at'] is None
 for stage in ('replied','scheduled','completed','opportunity','closed'):
  assert mark(stage)['status']==stage
 assert client.get('/api/people?group=history').json()[0]['status']=='closed'
 reopened=mark('completed')
 assert reopened['status']=='completed' and reopened['due_at'] is None
 assert [e['status'] for e in reversed(reopened['history'])]==[
  'skipped','ready','contacted','followed_up','replied','scheduled','completed','opportunity','closed','completed']
 assert not n.ensure(s,jid)
 assert not s.rows('SELECT * FROM delivery')

def test_research_settings_keep_application_pause(client):
 s=client.app.state.store;s.set('preferences',{'paused':True})
 assert client.put('/api/research/settings',json={'job_people':3}).status_code==200
 assert client.put('/api/research/settings',json={'general_paused':False}).status_code==400
 assert s.get('preferences')['paused']
 assert client.put('/api/research/settings',json={'start_hour':20,'runs_per_day':10}).status_code==400

def test_no_send_endpoint_and_csrf_required(client):
 csrf=client.headers.pop('X-Career-CSRF')
 assert client.post('/api/research/check').status_code==403
 client.headers['X-Career-CSRF']=csrf
 assert client.post('/api/people/x/send').status_code in (404,405)
 assert client.get('/api/research/viewer/../../controller-token').status_code!=200

def test_outreach_is_cached_per_job_context(client):
 s=client.app.state.store
 jobs=[s.upsert_job({'company':'Example','title':title,'status':'matched'})[0] for title in ('AI Engineer','Data Engineer')]
 pid,_=n.add_person(s,{'name':'Ada','role':'Engineer','url':'https://www.linkedin.com/in/ada','sources':[{'url':'https://example.org/team','quote':'Ada builds retrieval systems','context':'Ada builds retrieval systems and infrastructure.'}]},job_id=jobs[0])
 s.execute('INSERT INTO job_person(job_id,person_id,reason) VALUES(?,?,?)',(jobs[1],pid,'Relevant to both roles'))
 ai=client.app.state.ai
 s.execute("INSERT INTO outreach_draft VALUES (?,?,?,0)",(pid,jobs[0],'Old pitch'))
 bodies=['What do you test when a search gives plausible answers from the wrong document? Do you have 15 minutes to talk about retrieval quality?',
         'Does your retrieval system slow down with more queries or with longer documents? Could we compare notes for 10 minutes next week?',
         'What do you do when retrieval tests pass but users keep searching? Would you have 15 minutes to chat?']
 ai.decide=AsyncMock(side_effect=[{'message':text,'evidence_quote':'Ada builds retrieval systems'} for text in bodies])
 notes=[f'Hi Ada,\n\n{text}' for text in bodies]
 endpoint='/api/people/'+pid+'/draft'
 for jid,expected in [(jobs[0],notes[0]),(jobs[0],notes[0]),(jobs[1],notes[1])]:
  result=client.post(endpoint,json={'job_id':jid})
  assert result.status_code==200 and result.json()['text']==expected
 assert ai.decide.await_count==2
 context=ai.decide.call_args_list[0].args[2]
 assert context['sources'][0]['context']=='Ada builds retrieval systems and infrastructure.'
 assert context['topic']=='AI Engineer' and 'candidate_facts' not in context
 assert client.post(endpoint,json={'job_id':jobs[0],'refresh':True}).json()['text']==notes[2]
 drafts=client.get('/api/people/'+pid).json()['drafts']
 assert drafts=={jobs[0]:notes[2],jobs[1]:notes[1]}
 unrelated,_=s.upsert_job({'company':'Other','title':'Engineer'})
 assert client.post(endpoint,json={'job_id':unrelated}).status_code==400
 assert client.post(endpoint,json={}).status_code==400
 assert ai.decide.await_count==3
 assert not s.rows('SELECT * FROM draft') and not s.rows('SELECT * FROM delivery')
 assert s.one('SELECT status FROM person WHERE id=?',(pid,))['status']=='to_contact'

def test_outreach_profile_enrichment_is_read_only_and_optional(client):
 from app.research_access import ResearchUnavailable
 s=client.app.state.store;s.set('research_browser_mode','research')
 jid,_=s.upsert_job({'company':'Example','title':'AI Engineer'})
 pid,_=n.add_person(s,{'name':'Ada','url':'https://www.linkedin.com/in/ada'},job_id=jid)
 research=client.app.state.worker.research
 research.client.call=AsyncMock(return_value={'url':'https://www.linkedin.com/in/ada','text':'Ada builds developer tools.'})
 client.app.state.ai.decide=AsyncMock(return_value={'message':'What happened when someone first tried your developer tools without help? Would you have 15 minutes to talk?','evidence_quote':'Ada builds developer tools.'})
 assert client.post('/api/people/'+pid+'/draft',json={'job_id':jid}).status_code==200
 research.client.call.assert_awaited_once_with('read',url='https://www.linkedin.com/in/ada')
 assert client.get('/api/people/'+pid).json()['sources'][0]['context']=='Ada builds developer tools.'
 pid2,_=n.add_person(s,{'name':'Grace','url':'https://www.linkedin.com/in/grace'},job_id=jid)
 research.client.call=AsyncMock(side_effect=ResearchUnavailable('Sign in needed'))
 intro=client.post('/api/people/'+pid2+'/draft',json={'job_id':jid}).json()
 assert not intro['text'] and 'No verified work' in intro['notice']
 assert client.post('/api/people/'+pid2+'/draft',json={'job_id':jid}).json()==intro
 assert research.client.call.await_count==1
 assert client.app.state.ai.decide.await_count==1
 for quote,text in [('No source for this work','Your tools sound interesting.'),('Ada builds developer tools.','I applied and need a referral.')]:
  client.app.state.ai.decide.return_value={'message':text,'evidence_quote':quote}
  result=client.post('/api/people/'+pid+'/draft',json={'job_id':jid,'refresh':True}).json()
  assert result['notice'] and 'developer tools' in result['text'] and 'referral' not in result['text']
 assert 'developer tools' in client.get('/api/people/'+pid).json()['drafts'][jid]
 assert s.get('research_browser_mode')=='research'

def test_outreach_excludes_suggested_people_from_profile_evidence(client):
 s=client.app.state.store
 jid,_=s.upsert_job({'company':'Example','title':'Data Engineer'})
 source={'context':'Ada Example · Data Engineer\nExplore Premium profiles\nChris builds mapping tools',
         'quote':'Chris builds mapping tools'}
 pid,_=n.add_person(s,{'name':'Ada Example','company':'Example','url':'https://www.linkedin.com/in/ada',
                       'sources':[source]},job_id=jid)
 ai=client.app.state.ai
 ai.decide=AsyncMock(return_value={'message':'I am curious about your mapping tools.','evidence_quote':source['quote']})
 result=client.post('/api/people/'+pid+'/draft',json={'job_id':jid}).json()
 evidence=ai.decide.call_args.args[2]['sources'][0]
 assert evidence['context']=='Ada Example · Data Engineer' and not evidence['quote']
 assert 'mapping tools' not in result['text'] and result['notice']
 assert client.get('/api/people/'+pid).json()['sources'][0]==source


def test_outreach_weak_evidence_offers_intro_until_refresh_or_new_sources(client):
 s=client.app.state.store
 jid,_=s.upsert_job({'company':'Example','title':'AI Engineer'})
 contact={'name':'Ada','company':'Example','url':'https://www.linkedin.com/in/ada',
          'sources':[{'quote':'Ada, Engineer at Example'}]}
 pid,_=n.add_person(s,contact,job_id=jid)
 ai=client.app.state.ai
 ai.decide=AsyncMock(return_value={'message':'Your unrelated work was great.','evidence_quote':'A fabricated quote'})
 endpoint='/api/people/'+pid+'/draft'
 for refresh,count in [(False,1),(False,1),(True,2)]:
  draft=client.post(endpoint,json={'job_id':jid,'refresh':refresh}).json()
  assert ai.decide.await_count==count
  assert 'match a research source' in draft['notice'] and 'unrelated' not in draft['text']
  assert not draft['text']
 assert not client.get('/api/people/'+pid).json()['drafts']
 contact['sources']=[{'quote':'Ada builds\n  developer tools.'}]
 n.add_person(s,contact,job_id=jid)
 ai.decide.return_value={'message':'What happened when someone first tried your developer tools without help? Would you have 15 minutes to talk?','evidence_quote':'Ada builds developer tools.'}
 verified=client.post(endpoint,json={'job_id':jid}).json()
 assert 'developer tools' in verified['text'] and not verified.get('notice')
 assert ai.decide.await_count==3

def test_imported_messages_stay_accessible_without_job_or_reminder(client):
 from app.store import now
 s=client.app.state.store
 s.execute('INSERT INTO message VALUES(?,?,?,?,?,?,?,?,?,?)',('booking','thread','Recruiter <r@example.com>','Booking confirmed','Meeting details',now(),None,'interview','{}',1))
 rows=client.get('/api/messages?q=Booking').json()
 assert len(rows)==1 and rows[0]['job_id'] is None
 assert 'body' not in rows[0]
 assert client.get('/api/messages/booking').json()['body']=='Meeting details'

@pytest.mark.asyncio
async def test_legacy_telegram_buttons_cannot_change_state(client):
 from app.notify import Telegram
 from app.store import dump
 s=client.app.state.store;s.secret('telegram_token','fixture');s.set('telegram_chat',42)
 s.set('preferences',{'paused':False});tid=s.task('interview','Meeting','Attend')
 t=Telegram(s)
 updates=[{'update_id':i,'callback_query':{'id':str(i),'message':{'chat':{'id':42},'message_id':i},'data':action}} for i,action in enumerate(('pause','research_check','done:'+tid,'snooze:'+tid),1)]
 t.request=AsyncMock(side_effect=[updates,*[True for _ in range(8)]])
 await t.poll()
 assert not s.get('preferences')['paused']
 assert not s.get('research_recheck_requested',False)
 assert s.one('SELECT state FROM task WHERE id=?',(tid,))['state']=='open'
 assert 'snoozed_until' not in s.one('SELECT details FROM task WHERE id=?',(tid,))['details']
 assert sum(c.args[0]=='editMessageReplyMarkup' for c in t.request.call_args_list)==4

@pytest.mark.asyncio
async def test_old_button_cleanup_failure_does_not_block_polling(client):
 from app.notify import Telegram
 s=client.app.state.store;s.secret('telegram_token','fixture');s.set('telegram_chat',42)
 t=Telegram(s)
 update={'update_id':5,'callback_query':{'id':'old','message':{'chat':{'id':42},'message_id':1},'data':'research_check'}}
 t.request=AsyncMock(side_effect=[[update],True,ValueError('Message is not modified')])
 await t.poll()
 assert s.get('telegram_offset')==6
 assert not s.get('research_recheck_requested',False)


def test_reminder_email_list_is_unique_and_contains_only_linked_metadata(client):
 from app.store import now
 s=client.app.state.store
 for i in range(4):
  s.execute('INSERT INTO message VALUES(?,?,?,?,?,?,?,?,?,?)',(f'email{i}',f'thread{i}','Recruiter <r@example.com>',f'Subject {i}','Private body',now()+i,None,'interview','{}',1))
 tid=s.task('interview','Call','Details',details={'message_id':'email0','message_ids':['email0','email1','email2','email0']})
 rows=client.get('/api/tasks/'+tid+'/messages').json()
 assert [r['id'] for r in rows]==['email2','email1','email0']
 assert all(set(r)=={'id','subject','sender','received_at'} for r in rows)
 assert client.get('/api/tasks/missing/messages').status_code==404
 empty=s.task('question','No email','Manual reminder')
 assert client.get('/api/tasks/'+empty+'/messages').json()==[]
 client.cookies.clear()
 assert client.get('/api/tasks/'+tid+'/messages').status_code==401


def test_one_alert_can_be_shown_under_multiple_imported_jobs(client):
 from app.store import now
 s=client.app.state.store
 s.execute('INSERT INTO message VALUES(?,?,?,?,?,?,?,?,?,?)',('multi-alert','thread','Job alerts','Two jobs','Two job links',now(),None,'job_alert','{}',1))
 for company in ('First','Second'):
  jid,_=s.upsert_job({'company':company,'title':'Engineer'})
  s.event('job_alert_import','Imported from alert',jid,{'message_id':'multi-alert','source_url':'https://example.com/'+company})
  assert [m['id'] for m in client.get('/api/jobs/'+jid).json()['messages']]==['multi-alert']
 assert s.one("SELECT job_id FROM message WHERE id='multi-alert'")['job_id'] is None


def test_draft_research_is_bounded_and_separate_from_employer_context(client):
 s=client.app.state.store
 s.set('research_browser_mode','research')
 jid,_=s.upsert_job({'company':'Example','title':'Engineer','description':'The company tests a new search engine.'})
 pid,_=n.add_person(s,{'name':'Ada Example','company':'Example','role':'Engineer','url':'https://example.org/ada',
                       'sources':[{'quote':'Engineer at Example','context':'Ada Example, Engineer at Example'}]},job_id=jid)
 links=[{'url':f'https://engineering.example.org/blog/test-{i}'} for i in range(5)]
 read=AsyncMock(side_effect=[{'links':links},
    {'url':links[0]['url'],'text':'Another author at Example. '*20},
    {'url':links[1]['url'],'text':'By Ada Example at Example. We replayed failed queries before a release. '+'Content. '*20}])
 client.app.state.worker.research.client.call=read
 ai=client.app.state.ai
 ai.decide=AsyncMock(return_value={'message':'Did replaying failed queries ever change a release decision? Would you have 15 minutes to compare notes?',
                                   'evidence_quote':'We replayed failed queries before a release.'})
 endpoint='/api/people/'+pid+'/draft'
 response=client.post(endpoint,json={'job_id':jid}).json()
 assert response['work_url']==links[1]['url'] and read.await_count==3
 assert 'replaying failed queries' in response['text']
 context=ai.decide.call_args.args[2]
 assert context['sources'][0]['kind']=='public_work'
 assert 'new search engine' in context['employer_context_only']
 ai.decide.return_value={'message':'Could we discuss your new search engine for 10 minutes?','evidence_quote':'The company tests a new search engine.'}
 assert client.post(endpoint,json={'job_id':jid,'refresh':True}).json()['text']==response['text']
 assert read.await_count==3
 assert len(client.get('/api/people/'+pid).json()['sources'])==2
 assert not s.rows('SELECT * FROM delivery')


def test_weak_message_does_not_trigger_more_searches_or_appear_as_a_draft(client):
 s=client.app.state.store
 s.set('research_browser_mode','research')
 jid,_=s.upsert_job({'company':'Example','title':'Engineer'})
 pid,_=n.add_person(s,{'name':'Ada Example','company':'Example','url':'https://example.org/ada',
                       'sources':[{'context':'Ada Example builds search tools'}]},job_id=jid)
 read=AsyncMock(return_value={'links':[]})
 client.app.state.worker.research.client.call=read
 client.app.state.ai.decide=AsyncMock(return_value={'message':'Your work caught my eye. Could we talk for 15 minutes?',
                                                      'evidence_quote':'Ada Example builds search tools'})
 for _ in range(2):
  response=client.post('/api/people/'+pid+'/draft',json={'job_id':jid,'refresh':True}).json()
  assert not response['text'] and response['notice']
 assert read.await_count==1


def test_hunter_connection_uses_vault_and_never_starts_work(client,monkeypatch):
 from app import hunter
 s=client.app.state.store
 s.set('preferences',{'paused':True})
 url='/api/connections/hunter'
 key='temporary-test-value'
 validate=AsyncMock()
 monkeypatch.setattr(hunter,'validate',validate)
 assert client.post(url,json={'key':' '}).status_code==400
 validate.assert_not_called()
 assert client.post(url,json={'key':key}).json()=={'ok':True}
 validate.assert_awaited_once_with(key)
 state=client.get('/api/state')
 assert state.json()['connections']['hunter']=={'connected':True,'error':''}
 assert key not in state.text and key not in str(s.rows('SELECT * FROM secret'))
 validate.side_effect=hunter.HunterError('auth')
 failed=client.post(url,json={'key':'bad-example'})
 assert failed.status_code==400 and 'bad-example' not in failed.text
 assert s.secret('hunter_key')==key
 assert client.delete(url).status_code==200
 assert not s.secret('hunter_key')
 assert s.get('preferences')['paused'] and not s.rows('SELECT * FROM run')


@pytest.fixture
def contact(client,monkeypatch):
 from app import contact_email, openenrich
 monkeypatch.setattr(contact_email,'public_read',AsyncMock(return_value={'url':'https://example.org','text':'','links':[]}))
 monkeypatch.setattr(openenrich,'find',AsyncMock(return_value=None))
 s=client.app.state.store
 s.set('preferences',{'paused':False})
 s.secret('hunter_key','fixture-value')
 jid,_=s.upsert_job({'company':'Example','title':'AI Engineer','status':'matched'})
 s.update_job(jid,fit={'decision':'match','score':90,'networking':{'score':85}})
 n.ensure(s,jid)
 n.complete(s,s.one('SELECT * FROM research_run'),[{
     'name':'Ada Example','company':'Example','url':'https://example.org/ada','email_contact':None}])
 return s,s.one('SELECT id FROM person')['id']


@pytest.mark.asyncio
async def test_new_contact_fallback_keeps_hold_and_deduplicates(client,contact,monkeypatch):
 from app import hunter, contact_email
 s,pid=contact
 result={'address':'ada@example.org','source_url':hunter.FINDER,'quote':'Hunter · Inferred'}
 find=AsyncMock(return_value=result)
 monkeypatch.setattr(hunter,'find',find)
 run=s.claim(('contact_email',))
 assert run and run['job_id']
 await client.app.state.worker.perform(run)
 s.finish(run['id'])
 await contact_email.check(s,pid,manual=True)
 find.assert_awaited_once()
 assert find.await_args.args[2]['id']==pid
 assert s.one('SELECT state FROM networking_job')['state']=='held'
 assert not s.one("SELECT * FROM run WHERE kind='apply'")
 assert s.one('SELECT address,quote,source_url FROM contact_email')==result


@pytest.mark.asyncio
async def test_public_address_first_and_no_hunter_while_paused(contact,monkeypatch):
 from app import hunter, contact_email
 s,pid=contact
 find=AsyncMock(return_value=None)
 monkeypatch.setattr(hunter,'find',find)
 s.set('preferences',{'paused':True})
 assert not s.claim(('contact_email',))
 await contact_email.check(s,pid)
 find.assert_not_awaited()
 s.set('preferences',{'paused':False})
 read=AsyncMock(return_value={'url':'https://example.org/ada','text':'Ada Example at Example ada@example.org'})
 await contact_email.check(s,pid,read)
 await contact_email.check(s,pid)
 assert s.one('SELECT address FROM contact_email')['address']=='ada@example.org'
 find.assert_not_awaited()


@pytest.mark.parametrize('failure',['auth','quota','rate','temporary','opt_out',None])
def test_hunter_stops_without_repeated_requests(client,contact,monkeypatch,failure):
 from app import hunter
 s,pid=contact
 find=AsyncMock(return_value=None,side_effect=hunter.HunterError(failure) if failure else None)
 monkeypatch.setattr(hunter,'find',find)
 path=f'/api/people/{pid}/hunter'
 assert client.post(path).status_code==(400 if failure else 200)
 client.post(path)
 find.assert_awaited_once()
 state=client.get('/api/state').json()['connections']['hunter']
 assert bool(state['error'])==(failure not in (None,'opt_out'))
 if failure in (None,'opt_out'):
  assert s.one('SELECT state FROM contact_email')['state']==(failure or 'hunter_miss')
 assert s.one('SELECT state FROM networking_job')['state']=='held'


@pytest.mark.asyncio
async def test_hunter_discards_result_after_disconnect(contact,monkeypatch):
 from app import hunter, contact_email
 s,pid=contact
 async def disconnect(store,key,person):
  s.secret('hunter_key',delete=True)
  return {'address':'ada@example.org','source_url':hunter.FINDER,'quote':'Hunter · Inferred'}
 monkeypatch.setattr(hunter,'find',disconnect)
 await contact_email.check(s,pid)
 assert not s.one('SELECT * FROM contact_email')


@pytest.mark.asyncio
async def test_public_miss_does_not_discard_concurrent_hunter_match(contact,monkeypatch):
 from app import hunter, contact_email
 s,pid=contact
 async def finish_public_search(store,key,person):
  contact_email.save(s,pid,None,'not_found')
  return {'address':'ada@example.org','source_url':hunter.FINDER,'quote':'Hunter · Inferred'}
 monkeypatch.setattr(hunter,'find',finish_public_search)
 await contact_email.check(s,pid)
 assert s.one('SELECT address FROM contact_email')['address']=='ada@example.org'

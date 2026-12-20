import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
import httpx
import pytest
from app.store import Store,now
from app.mail import Gmail,MODIFY_SCOPE,classify_known_mail
from app.worker import Worker
from app.job_links import posting_url
from app.job_import import import_posting
from app.research_access import allowed_request
from test_job_alert_import import wrapper,page,URL

@pytest.fixture
def store(tmp_path):return Store(tmp_path)

def receipt(store,processed=0,sender='Supabase Hiring Team <no-reply@ashbyhq.com>'):
    store.execute('INSERT INTO message VALUES(?,?,?,?,?,?,?,?,?,?)',('receipt','thread',sender,'Thanks for applying to Supabase 🚀','Thanks for applying to Supabase.',now(),None,'receipt' if processed else None,'{}',processed))

def submitted(store,title='Engineer',age=2):
    jid,_=store.upsert_job({'company':'Supabase','title':title,'url':'https://example.com/'+title,'status':'uncertain','submission_state':'pending'})
    store.event('submitting','Submit started',jid)
    store.execute("UPDATE event SET created_at=? WHERE job_id=?",(now()-age,jid))
    return jid

@pytest.mark.parametrize('processed',[0,1])
def test_generic_receipt_links_unique_recent_submission_without_repeating(store,processed):
    jid=submitted(store);receipt(store,processed)
    classify_known_mail(store);classify_known_mail(store)
    m=store.one('SELECT * FROM message')
    assert m['job_id']==jid and m['category']=='receipt'
    assert json.loads(m['details'])['job_id']==jid
    assert store.job(jid)['submission_state']=='confirmed'
    assert len(store.rows("SELECT * FROM event WHERE kind='email_receipt'"))==1


@pytest.mark.asyncio
@pytest.mark.parametrize('route',['known','classified','low_confidence'])
async def test_receipt_resolves_only_the_confirmed_applications_blockers(store,route):
    from app.mail import classify_pending
    jid=submitted(store)
    receipt(store)
    if route!='known':
        store.update_job(jid,status='needs_you',submission_state='none')
        store.execute("UPDATE message SET subject='Application to Supabase'")
    issue=store.task('browser','Application was not sent','Prior attempt failed',jid)
    if route=='known':store.task('submission_uncertain','No receipt','Waiting',jid)
    followup=store.task('followup','Check in','Next week',jid)
    other=store.task('browser','Another application','Another blocker',submitted(store,'Other',age=900))
    ai=SimpleNamespace(decide=AsyncMock(return_value={'category':'receipt','job_id':jid,
        'summary':'Employer receipt','confidence':.6 if route=='low_confidence' else .99,
        'action':'Review message','deadline':None,'job_links':[]}))
    await classify_pending(store,ai)
    assert ai.decide.await_count==int(route!='known')
    assert store.one("SELECT state FROM task WHERE id=?",(followup,))['state']=='open'
    assert store.one("SELECT state FROM task WHERE id=?",(other,))['state']=='open'
    if route=='low_confidence':
        assert store.job(jid)['status']=='needs_you'
        assert store.one("SELECT state FROM task WHERE id=?",(issue,))['state']=='open'
        return
    assert store.job(jid)['status']=='applied' and store.job(jid)['submission_state']=='confirmed'
    assert not store.one("SELECT 1 FROM task WHERE job_id=? AND kind IN ('browser','submission_uncertain') AND state='open'",(jid,))
    assert store.one("SELECT body FROM task WHERE id=? AND resolved_at IS NOT NULL",(issue,))['body']=='Prior attempt failed'
    assert not store.one("SELECT 1 FROM run WHERE kind='apply'")

@pytest.mark.parametrize('subject,body',[
    ('🎵 Thanks for applying to Supabase, Candidate','Thank you for your interest in the Data Engineer, Operations role at Supabase. We’ve received your application.'),
    ('Thanks again for applying to Supabase!', 'Thanks for applying to Supabase!'),
    ('Thanks for your interest in Supabase!', 'Thank you so much for applying to Supabase - we’re letting you know that we received your application for the Data Engineer, Operations role.'),
    ('Thank you for your Supabase application!', 'We’re reviewing your application.'),
    ('Thanks for your interest in Supabase!', 'We received your application for the Data Engineer, Operations position.'),
])
def test_trusted_receipt_variants_relink_processed_mail_once(store,subject,body):
    jid=submitted(store,'Data Engineer, Operations')
    store.update_job(jid,status='rejected')
    receipt(store,processed=1)
    store.execute('UPDATE message SET subject=?,body=?,details=?',(subject,body,'{"confidence":0.98}'))
    classify_known_mail(store)
    classify_known_mail(store,message_id='receipt')
    row=store.one('SELECT * FROM message')
    assert row['job_id']==jid and json.loads(row['details'])['confidence']==.98
    assert store.job(jid)['status']=='rejected'
    assert len(store.rows("SELECT 1 FROM event WHERE kind='email_receipt'"))==1


@pytest.mark.parametrize('body',[
    'Thank you for applying to the Cloud Support Engineer position at Supabase.',
    'Thank you for taking the time to apply to our Cloud Support Engineer opening at Supabase!',
])
def test_receipt_uses_exact_body_title_between_close_submissions(store,body):
    intended=submitted(store,'Cloud Support Engineer',age=55)
    shorter=submitted(store,'Support Engineer',age=5)
    receipt(store)
    store.execute("UPDATE message SET body=?",(body,))
    classify_known_mail(store)
    assert store.one('SELECT job_id FROM message')['job_id']==intended
    assert store.job(shorter)['submission_state']=='pending'


@pytest.mark.parametrize('subject,body',[
    ('Thanks for applying to Supabase!', 'Thank you for applying to the Senior Engineer position at Supabase.'),
    ('Thanks for applying to Supabase!', 'Your application for the Engineer position at Another Company.'),
    ('Thanks for applying to Supabase!', 'We received your application but will not be moving forward.'),
    ('Thanks for your interest in Supabase!', 'Please apply today.'),
    ('Thanks for your interest in Supabase!', 'We received your application. We have moved forward with another candidate.'),
    ('Thanks for applying to Supabase!', 'We won’t be moving forward with your application.'),
    ('Thanks for applying to Supabase!', 'We received your application for Senior Engineer at Supabase.'),
    ('Thanks for applying to Supabase, Inc.', 'We received your application.'),
    ('Thanks for applying to Supabase!', 'Your application for the Engineer position at Supabase. Your application for the Designer position at Supabase.'),
])
def test_conflicting_or_insufficient_body_does_not_confirm(store,subject,body):
    jid=submitted(store)
    receipt(store)
    store.execute('UPDATE message SET subject=?,body=?',(subject,body))
    classify_known_mail(store)
    assert store.one('SELECT job_id FROM message')['job_id'] is None
    assert store.job(jid)['submission_state']=='pending'


@pytest.mark.parametrize('case',['two_jobs','old_attempt','no_attempt','wrong_sender'])
def test_generic_receipt_never_guesses_association(store,case):
    jid=submitted(store,age=3600 if case=='old_attempt' else 2)
    if case=='two_jobs':submitted(store,'Other')
    if case=='no_attempt':store.execute("DELETE FROM event WHERE kind='submitting'")
    receipt(store,sender='no-reply@ashbyhq.com.attacker.test' if case=='wrong_sender' else 'no-reply@ashbyhq.com')
    classify_known_mail(store)
    assert store.one('SELECT job_id FROM message')['job_id'] is None
    assert store.job(jid)['submission_state']=='pending'
    if case!='wrong_sender':assert store.one('SELECT category FROM message')['category']=='receipt'


@pytest.mark.parametrize('recorded_offset',[-60,60])
def test_manual_application_receipt_links_before_or_after_recording(store,recorded_offset):
    jid,_=store.upsert_job({'company':'Supabase','title':'AI Engineer','status':'applied',
        'submission_state':'manual','applied_at':now()+recorded_offset})
    receipt(store,processed=1)
    classify_known_mail(store);classify_known_mail(store)
    assert store.one('SELECT job_id FROM message')['job_id']==jid
    assert store.job(jid)['submission_state']=='confirmed'
    assert len(store.rows("SELECT * FROM event WHERE kind='email_receipt'"))==1
    assert not store.rows("SELECT * FROM event WHERE kind='submitting'")


@pytest.mark.parametrize('age,other,matched',[(120,False,True),(601,False,False),(60,True,False)])
def test_agent_issue_report_after_generic_receipt(store,age,other,matched):
    from app.sessions import report
    jid,_=store.upsert_job({'company':'Supabase','title':'AI Engineer','status':'needs_you'})
    receipt(store,processed=1)
    store.execute('UPDATE message SET received_at=?',(now()-age,))
    report(store,jid,{'outcome':'pending'})
    if other:submitted(store,'Other',age=age+2)
    classify_known_mail(store)
    assert store.one('SELECT job_id FROM message')['job_id']==(jid if matched else None)
    assert store.job(jid)['submission_state']==('confirmed' if matched else 'pending')
    assert bool(store.one("SELECT 1 FROM task WHERE job_id=? AND state='open' AND kind='submission_uncertain'",(jid,)))!=matched


@pytest.mark.parametrize('case',['old','two_manual','manual_and_bot','wrong_company','wrong_sender'])
def test_manual_receipt_matching_keeps_evidence_and_ambiguity_guards(store,case):
    jid,_=store.upsert_job({'company':'Other' if case=='wrong_company' else 'Supabase',
        'title':'AI Engineer','status':'applied','submission_state':'manual',
        'applied_at':now()-(3600 if case=='old' else 30)})
    if case=='two_manual':store.upsert_job({'company':'Supabase','title':'Other role',
        'status':'applied','submission_state':'manual','applied_at':now()})
    if case=='manual_and_bot':submitted(store)
    receipt(store,sender='no-reply@ashbyhq.com.fake.test' if case=='wrong_sender' else 'no-reply@ashbyhq.com')
    classify_known_mail(store)
    assert store.one('SELECT job_id FROM message')['job_id'] is None
    assert store.job(jid)['submission_state']=='manual'


@pytest.mark.asyncio
@pytest.mark.parametrize('category,status',[('interview','interview'),('assessment','assessment'),('rejection','rejected')])
async def test_manual_applications_follow_normal_thread_and_status_tracking(store,category,status):
    from app.mail import classify_pending
    jid,_=store.upsert_job({'company':'Supabase','title':'AI Engineer','status':'applied',
        'submission_state':'manual','applied_at':now()})
    receipt(store);classify_known_mail(store)
    issue=store.task('browser','Application was not sent','Prior attempt failed',jid)
    store.execute('INSERT INTO message VALUES(?,?,?,?,?,?,?,?,?,?)',('followup','thread',
        'Recruiter <recruiting@supabase.com>','An update on your application','Our next update.',
        now(),None,None,'{}',0))
    async def decide(purpose,prompt,payload,*args):
        assert payload['known_thread_job']==jid
        assert any(j['id']==jid for j in payload['jobs'])
        return {'category':category,'job_id':jid,'summary':'Recruiter update',
            'action':'Review the update','deadline':None,'confidence':.99,'job_links':[]}
    await classify_pending(store,SimpleNamespace(decide=decide))
    assert store.job(jid)['status']==status
    assert store.one("SELECT state FROM task WHERE id=?",(issue,))['state']=='done'
    assert store.one("SELECT job_id FROM message WHERE id='followup'")['job_id']==jid

@pytest.mark.asyncio
async def test_unlinked_receipt_still_gets_applications_label(store):
    receipt(store,1)
    store.set('gmail_organize_enabled',True);store.set('gmail_email','test@example.com');store.set('profile',{'email':'test@example.com'})
    store.secret('gmail_tokens',{'scope':MODIFY_SCOPE})
    gmail=Gmail(store)
    gmail.request=AsyncMock(side_effect=[httpx.Response(200,json={'labels':[{'name':'Applications','id':'label'}]},request=httpx.Request('GET','https://example.com/labels')),httpx.Response(204,request=httpx.Request('POST','https://example.com/batchModify'))])
    assert await gmail.organize()==1
    assert gmail.request.call_args.args==('POST','/messages/batchModify')
    payload=gmail.request.call_args.kwargs['json']
    assert payload=={'ids':['receipt'],'addLabelIds':['label','INBOX'],'removeLabelIds':[]}
    assert store.one('SELECT job_id FROM message')['job_id'] is None
    assert not store.rows('SELECT * FROM job')

def test_checkins_close_after_rejection_but_keep_waiting_applications(store):
    jobs=[]
    for company,status in [('Rejected','rejected'),('Waiting','applied'),('Interview','interview')]:
        jid,_=store.upsert_job({'company':company,'title':'Engineer','status':status,'submission_state':'confirmed','applied_at':now()-86400*8})
        store.task('followup','Optional check-in','Reminder',jid,key='followup:'+jid);jobs.append(jid)
    Worker(store,None,None,None,None).schedule_followups(now()-86400*5,5)
    assert [r['job_id'] for r in store.rows("SELECT job_id FROM task WHERE state='open'")]==[jobs[1]]

@pytest.mark.asyncio
async def test_sponsored_indeed_redirect_is_read_only_and_deduplicates_final_posting(store):
    target='https://www.indeed.com/pagead/clk?ad='+'a'*50
    source=wrapper(target)
    assert posting_url(source)==target
    assert allowed_request(target) and not allowed_request(target,'POST')
    assert not allowed_request('https://www.indeed.com/pagead/clk?apply=true')
    jid,_=store.upsert_job({'company':'Example','title':'Engineer','url':URL,'status':'applied','submission_state':'confirmed'})
    store.set('research_browser_mode','research')
    research=SimpleNamespace(client=SimpleNamespace(call=AsyncMock(return_value=page())))
    assert await import_posting(store,research,{'url':source})==jid
    assert len(store.rows('SELECT * FROM job'))==1
    assert not store.rows('SELECT * FROM run')

@pytest.mark.parametrize('subject,body',[
 ('Verify your email','Enter the following code below to complete the verification process: 123456. The code expires after 15 minutes.'),
 ('Confirm your identity','Confirm your identity using the one-time pass code : 123456. This code will expire in 10 minutes.'),
 ('Confirm your identity for job Data Engineer - 1234567','Confirm your identity using this code: 123456. The code expires in 10 minutes.'),
])
@pytest.mark.asyncio
async def test_body_codes_never_create_recruiter_followups(store,subject,body):
 from app.mail import classify_pending
 store.execute('INSERT INTO message VALUES(?,?,?,?,?,?,?,?,?,?)',('otp','otp-thread','Hiring team',subject,body,now(),None,None,'{}',0))
 ai=SimpleNamespace(decide=AsyncMock())
 await classify_pending(store,ai)
 assert store.one('SELECT category FROM message')['category']=='verification'
 assert not store.rows('SELECT * FROM task')
 ai.decide.assert_not_called()
 assert '123456' not in store.one('SELECT details FROM message')['details']


def test_repair_code_closes_only_its_email_followup_and_preserves_application(store):
 from app.store import dump
 jid=submitted(store)
 store.execute('INSERT INTO message VALUES(?,?,?,?,?,?,?,?,?,?)',('otp','thread','AARP','Verify your email','Enter the following code: 123456',now(),jid,'question',dump({'gmail_label':'Follow-ups'}),1))
 wrong=store.task('question','Verify','Code',jid,key='email:otp',details={'message_id':'otp'})
 real=store.task('interview','Interview','Attend',jid,key='email:real')
 uncertain=store.task('submission_uncertain','Check receipt','Waiting',jid)
 from app.notify import Telegram
 Telegram(store).queue('task:'+wrong,'Code reminder',wrong)
 classify_known_mail(store,message_id='otp')
 assert store.one('SELECT category FROM message')['category']=='verification'
 assert store.one('SELECT state FROM task WHERE id=?',(wrong,))['state']=='done'
 assert all(store.one('SELECT state FROM task WHERE id=?',(tid,))['state']=='open' for tid in (real,uncertain))
 assert store.job(jid)['submission_state']=='pending'
 assert store.one('SELECT state FROM delivery')['state']=='suppressed'
 assert json.loads(store.one('SELECT details FROM message')['details'])['gmail_label']=='Follow-ups'  # label mover needs the previous label


def test_real_interview_with_login_instructions_is_not_a_code_notice():
 from app.mail import is_verification_message
 assert not is_verification_message({'subject':'Interview invitation','body':'Your interview is at 10:00. Sign in using your one-time pass code 123456 before joining.'})
 assert not is_verification_message({'subject':'Application received','body':'Your job ID is 123456. Thanks for applying.'})

@pytest.mark.asyncio
async def test_targeted_label_repair_preserves_inbox_and_unrelated_mail(store):
 from app.store import dump
 for mid in ['otp','unrelated']:
  store.execute('INSERT INTO message VALUES(?,?,?,?,?,?,?,?,?,?)',(mid,mid,'AARP','Verify your email','Code',now(),None,'verification',dump({'gmail_label':'Follow-ups'}),1))
 store.set('gmail_organize_enabled',True);store.set('gmail_email','test@example.com');store.set('profile',{'email':'test@example.com'});store.secret('gmail_tokens',{'scope':MODIFY_SCOPE})
 gmail=Gmail(store)
 gmail.request=AsyncMock(side_effect=[httpx.Response(200,json={'labels':[{'name':'Confirmation codes','id':'codes'},{'name':'Follow-ups','id':'followups'}]},request=httpx.Request('GET','https://example.com/labels')),httpx.Response(204,request=httpx.Request('POST','https://example.com/batchModify'))])
 assert await gmail.organize(message_ids=['otp'])==1
 assert gmail.request.call_args.kwargs['json']=={'ids':['otp'],'addLabelIds':['codes'],'removeLabelIds':['followups']}
 assert json.loads(store.one("SELECT details FROM message WHERE id='unrelated'")['details'])['gmail_label']=='Follow-ups'


@pytest.mark.parametrize('case',['recent','unconfirmed','lookalike','missing_title','duplicate','pending_duplicate'])
def test_direct_employer_receipt_only_attaches_to_an_already_confirmed_exact_role(store,case):
    title='Data Engineer, Integrations'
    jid=submitted(store,title)
    if case!='unconfirmed':
        store.update_job(jid,status='applied',submission_state='confirmed',applied_at=now())
    if case in ('duplicate','pending_duplicate'):
        other,_=store.upsert_job({'company':'Supabase','title':title,'url':'https://example.org/also',
                                  'status':'applied','submission_state':'confirmed','applied_at':now()})
        if case=='pending_duplicate':store.update_job(other,status='uncertain',submission_state='pending')
        store.event('submitting','Submission started',other)
    domain='supabase.com.attacker.test' if case=='lookalike' else 'supabase.com'
    receipt(store,sender='recruiting@'+domain)
    if case!='missing_title':
        store.execute("UPDATE message SET body=?",('Thanks for submitting your application for the '+title+' role!',))
    classify_known_mail(store)
    assert store.one('SELECT job_id FROM message')['job_id']==(jid if case=='recent' else None)
    if case=='unconfirmed':assert store.job(jid)['submission_state']=='pending'


@pytest.mark.parametrize('body',[
    'We received your application for Senior Engineer.',
    'We received your application. Please schedule your interview here.',
    'We received your application and have decided to go with another candidate.',
    'We received your application. Please complete the assessment by Tuesday.',
])
def test_branded_subject_does_not_hide_a_conflict_or_recruiter_action(store,body):
    jid=submitted(store)
    receipt(store)
    store.execute("UPDATE message SET subject=?,body=?",('Thanks for your interest in Supabase',body))
    classify_known_mail(store)
    assert not store.one("SELECT processed FROM message")['processed']
    assert store.job(jid)['submission_state']=='pending'


def test_shared_gmail_thread_cannot_identify_a_single_application(store):
    from app.knowledge import mail_jobs
    for i in range(2):
        jid=submitted(store,'Role '+str(i))
        store.execute('INSERT INTO message VALUES(?,?,?,?,?,?,?,?,?,?)',
                      (str(i),'shared','Example','Receipt','',now(),jid,'receipt','{}',1))
    msg={'sender':'Example','subject':'Thanks for applying to Supabase','body':'Hello','thread_id':'shared'}
    assert mail_jobs(store,msg)[1] is None


@pytest.mark.parametrize('other_age,expected',[(70,'new'),(1,None),(70,'existing')])
def test_verification_association_preserves_links_and_requires_a_unique_attempt(store,other_age,expected):
    first=submitted(store,'Engineer',age=other_age)
    second=submitted(store,'Designer',age=1)
    receipt(store)
    store.execute("UPDATE message SET subject='Security code for Supabase',job_id=?",
                  (first if expected=='existing' else None,))
    classify_known_mail(store)
    assert store.one("SELECT job_id FROM message")['job_id']=={'existing':first,'new':second,None:None}[expected]
    assert all(store.job(jid)['submission_state']=='pending' for jid in (first,second))

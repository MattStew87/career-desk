import base64
import asyncio
import json
from datetime import datetime,timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from app.mail import Gmail,classify_pending
from app.notify import Telegram
from app.profile import Preferences,Profile
from app.providers import AI,CodexClient,ProviderUnavailable,DailyLimitReached,TemporaryProviderError
from app.store import Store,dump,now,uid
from app.worker import Worker
from app.browser import ApplicationStepLimit


@pytest.fixture
def store(tmp_path):
    s=Store(tmp_path/'connections')
    s.set('profile',Profile(email='candidate@example.com').model_dump())
    s.set('gmail_email','candidate@example.com')
    s.secret('gmail_client',{'client_id':'fixture-client','client_secret':'fixture-secret'})
    s.secret('gmail_tokens',{'access_token':'old-token','refresh_token':'test-refresh','expires_at':now()+3600})
    return s


def encoded(text): return base64.urlsafe_b64encode(text.encode()).decode().rstrip('=')


@pytest.mark.parametrize('status,submission,attempts,retry',[
    ('applying','none',0,True),('queued','none',1,True),
    ('queued','none',2,False),('uncertain','pending',0,False),('skipped','none',0,False),
])
@pytest.mark.parametrize('error',[TemporaryProviderError('Incomplete AI response'),ApplicationStepLimit('Step limit')])
def test_temporary_application_errors_retry_with_a_bound_and_never_resubmit(store,status,submission,attempts,retry,error):
    jid,_=store.upsert_job({'company':'Fixture','title':'Engineer','status':status,'submission_state':submission})
    rid=store.enqueue('apply',jid);store.execute('UPDATE run SET attempts=? WHERE id=?',(attempts,rid))
    run=store.claim()
    worker=Worker(store,None,None,None,None)
    assert worker.retry_application(run,error) is retry
    updated=store.one('SELECT * FROM run WHERE id=?',(rid,))
    if retry:
        assert updated['state']=='queued' and updated['available_at']>now()
        assert store.job(jid)['status']=='queued'
        assert not store.rows("SELECT * FROM task WHERE state='open'")
    else:
        assert updated['state']=='running'
        assert store.job(jid)['status']==status


@pytest.mark.asyncio
async def test_receipt_watch_reads_only_idle_pending_pages_and_keeps_syncing(store):
    sessions={};jobs=[]
    for i,(state,busy,closed) in enumerate([('pending',False,False),('pending',True,False),('confirmed',False,False),('pending',False,True),('pending',False,False)]):
        jid,_=store.upsert_job({'company':f'Fixture {i}','title':'Engineer','submission_state':state})
        sessions[jid]={'busy':busy,'page':SimpleNamespace(is_closed=lambda closed=closed:closed)};jobs.append(jid)
    browser=SimpleNamespace(sessions=sessions,confirmed=AsyncMock(return_value=True),manual_active=lambda jid:jid==jobs[-1])
    gmail=SimpleNamespace(sync=AsyncMock())
    worker=Worker(store,None,browser,gmail,None)
    await worker.check_mail()
    browser.confirmed.assert_awaited_once_with(jobs[0],retained=True);gmail.sync.assert_awaited_once()
    browser.confirmed.side_effect=RuntimeError('Page was evicted')
    await worker.check_mail()
    assert gmail.sync.await_count==2


@pytest.mark.asyncio
async def test_greenhouse_eight_digit_code_is_recent_and_matches_the_employer(store):
    gmail=Gmail(store);gmail.sync=AsyncMock()
    def message(sender,company,code,stamp):
        store.execute('INSERT INTO message VALUES(?,?,?,?,?,?,?,?,?,?)',(uid(),'thread',sender,'Security code for your application to '+company,'Your security code is '+code,stamp,None,'verification','{}',1))
    start=now()
    message('no-reply@us.greenhouse-mail.io','Affirm','12345678',start)
    message('no-reply@us.greenhouse-mail.io','Different employer','87654321',start)
    message('no-reply@greenhouse-mail.io.evil.example','Affirm','99999999',start)
    message('no-reply@us.greenhouse-mail.io','Affirm','11111111',start-3600)
    assert await gmail.verification_code('job-boards.greenhouse.io',start-5,company='Affirm')=='12345678'
    assert await gmail.verification_code('unrelated.example',start-5,company='Affirm') is None
    message('no-reply@us.greenhouse-mail.io','Affirm','22222222',start+1)
    assert await gmail.verification_code('job-boards.greenhouse.io',start-5,company='Affirm')=='22222222'
    message('no-reply@us.greenhouse-mail.io','Affirm','33333333',start+1)
    assert await gmail.verification_code('job-boards.greenhouse.io',start-5,company='Affirm') is None


@pytest.mark.asyncio
async def test_site_login_code_can_omit_the_employer_name(store):
    gmail=Gmail(store);gmail.sync=AsyncMock()
    store.execute('INSERT INTO message VALUES(?,?,?,?,?,?,?,?,?,?)',(uid(),'thread','login@accounts.example.com','Your sign-in code','Your verification code is 123456',now(),None,'verification','{}',1))
    assert await gmail.verification_code('accounts.example.com',now()-60,company='Employer')=='123456'
    assert await gmail.verification_code('different.example',now()-60,company='Employer') is None


@pytest.mark.asyncio
async def test_five_minute_watch_checks_every_thirty_seconds_even_with_active_application(store,monkeypatch):
    stamp=[1000.]
    monkeypatch.setattr('app.worker.now',lambda:stamp[0])
    calls=[]
    async def sync(): calls.append(stamp[0])
    async def sleep(seconds): stamp[0]+=seconds
    monkeypatch.setattr('app.worker.asyncio.sleep',sleep)
    store.set('submission_mail_watch_until',1300.)
    worker=Worker(store,None,None,SimpleNamespace(sync=sync),None)
    worker.active={'kind':'apply'}
    await worker.watch_submission_mail()
    assert calls==list(range(1000,1300,30))
    assert stamp[0]==1300


@pytest.mark.asyncio
async def test_inbox_and_application_calls_share_daily_budget_atomically(store):
    store.set('preferences',Preferences(provider='api_only',model_api='fixture',daily_model_call_limit=10).model_dump())
    store.secret('openai_key','fixture')
    for _ in range(9): store.execute('INSERT INTO usage VALUES(?,?,?,?,?,?,?,?,?)',(uid(),'api','fixture','application',1,1,0,None,now()))
    release=asyncio.Event()
    async def response(*args):
        await release.wait()
        return {'ok':True},{'input_tokens':1,'output_tokens':1}
    ai=AI(store);ai.api=AsyncMock(side_effect=response)
    tasks=[asyncio.create_task(ai.decide(purpose,'',{},{})) for purpose in ('application','email')]
    await asyncio.sleep(0);release.set()
    results=await asyncio.gather(*tasks,return_exceptions=True)
    assert sum(isinstance(r,DailyLimitReached) for r in results)==1
    assert ai.api.call_count==1
    assert store.one('SELECT count(*) n FROM usage')['n']==10


@pytest.mark.asyncio
@pytest.mark.parametrize('account_type', ['chatgpt', 'apiKey', None])
async def test_codex_status_clears_old_login_error_only_for_subscription_sign_in(store,account_type):
    error={'success':False,'error':'device auth timed out after 15 minutes'}
    store.set('codex_login_result',error)
    codex=CodexClient(store)
    codex.request=AsyncMock(side_effect=[
        {'account':{'type':account_type,'email':'candidate@example.com'} if account_type else None},
        ProviderUnavailable('Rate limits temporarily unavailable'),
    ])
    status=await codex.status()
    assert status['connected']==(account_type=='chatgpt')
    assert store.get('codex_login_result')==(None if status['connected'] else error)


@pytest.mark.asyncio
async def test_codex_status_failure_keeps_login_error(store):
    error={'success':False,'error':'device auth timed out after 15 minutes'}
    store.set('codex_login_result',error)
    codex=CodexClient(store)
    codex.request=AsyncMock(side_effect=ProviderUnavailable('Codex connection closed'))
    assert not (await codex.status())['connected']
    assert store.get('codex_login_result')==error


@pytest.mark.asyncio
async def test_codex_account_update_supersedes_expired_login_attempt(store):
    codex=CodexClient(store)
    stream=asyncio.StreamReader()
    codex.proc=SimpleNamespace(stdout=stream)
    for method,params in [
        ('account/login/completed',{'success':False,'error':'device auth timed out after 15 minutes'}),
        ('account/updated',{'authMode':'chatgpt'}),
    ]:
        stream.feed_data((dump({'method':method,'params':params})+'\n').encode())
    stream.feed_eof()
    await codex._read()
    assert store.get('codex_connected')
    assert store.get('codex_login_result')=={'success':True,'error':None}


@pytest.mark.asyncio
async def test_gmail_initial_sync_refresh_incremental_and_dedup(store):
    calls=[]
    def respond(request):
        path=request.url.path;calls.append((path,request.headers.get('authorization'),dict(request.url.params)))
        if path=='/token':
            assert b'refresh_token=test-refresh' in request.content
            return httpx.Response(200,json={'access_token':'fresh-token','expires_in':3600})
        if request.headers.get('authorization')=='Bearer old-token': return httpx.Response(401,json={})
        if path.endswith('/profile'): return httpx.Response(200,json={'historyId':'10','emailAddress':'candidate@example.com'})
        if path.endswith('/messages'): return httpx.Response(200,json={'messages':[{'id':'mail-1'}]})
        if path.endswith('/history'): return httpx.Response(200,json={'historyId':'11','history':[{'messagesAdded':[{'message':{'id':'mail-1'}},{'message':{'id':'mail-2'}}]}]})
        if '/messages/mail-' in path:
            return httpx.Response(200,json={'id':path.split('/')[-1],'threadId':'t1','internalDate':str(int(now()*1000)),'labelIds':['INBOX'],'payload':{'mimeType':'multipart/alternative','headers':[{'name':'From','value':'recruiter@example.com'},{'name':'Subject','value':'Interview request'}],'parts':[{'mimeType':'text/plain','body':{'data':encoded('Can we meet Tuesday?')}},{'mimeType':'text/html','body':{'data':encoded('<p>Can we meet Tuesday?</p>')}}]}})
        raise AssertionError(path)
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        gmail=Gmail(store,client)
        await gmail.sync();assert store.get('gmail_history')=='10'
        await gmail.sync();assert store.get('gmail_history')=='11'
    assert len(store.rows('SELECT * FROM message'))==2
    assert store.one('SELECT body FROM message')['body']=='Can we meet Tuesday?'
    assert store.secret('gmail_tokens')['refresh_token']=='test-refresh'
    assert sum(1 for path,_,_ in calls if path=='/token')==1
    assert any(params.get('startHistoryId')=='10' for _,_,params in calls)


@pytest.mark.asyncio
async def test_wrong_mailbox_is_not_sent_to_classifier(store):
    store.set('gmail_email','wrong@example.com')
    with pytest.raises(ValueError,match='intended Gmail'): await Gmail(store).sync()
    assert store.get('gmail_error')


@pytest.mark.asyncio
async def test_oauth_state_is_single_use(store):
    gmail=Gmail(store)
    gmail.start('http://localhost:56750/api/gmail/callback')
    pending=store.secret('gmail_oauth')
    with pytest.raises(ValueError,match='expired'): await gmail.exchange('test-code','wrong-state')
    assert store.secret('gmail_oauth')['state']==pending['state']
    def respond(request):
        if request.url.path=='/token':return httpx.Response(200,json={'access_token':'access','refresh_token':'refresh','expires_in':3600})
        return httpx.Response(200,json={'emailAddress':'candidate@example.com'})
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        gmail.client=client
        assert await gmail.exchange('test-code',pending['state'])=='candidate@example.com'
        with pytest.raises(ValueError):await gmail.exchange('test-code',pending['state'])


@pytest.mark.asyncio
async def test_email_updates_and_action_deadlines_are_grounded(store):
    j1,_=store.upsert_job({'company':'Interview Co','title':'Backend Engineer','status':'applied'})
    j2,_=store.upsert_job({'company':'Other Co','title':'Database Engineer','status':'applied'})
    messages=[('m1','interview','Interview Co','Interview request',j1),('m2','rejection','Other Co','Application update',j2),('m3','question','Unknown','Quick question',None)]
    for mid,category,sender,subject,_ in messages:
        store.execute('INSERT INTO message VALUES(?,?,?,?,?,?,?,?,?,?)',(mid,mid+'-thread',sender,subject,'Message content',now(),None,None,'{}',0))
    class AI:
        async def decide(self,purpose,instructions,payload,schema):
            row=next(m for m in messages if m[3]==payload['email']['subject'])
            return {'category':row[1],'job_id':row[4] if row[4] else 'invented-job','summary':'Needs attention' if row[1]!='rejection' else 'The employer declined your application.','action':'Choose an interview time','deadline':'2026-11-25T17:00:00-05:00' if row[1]=='interview' else None,'confidence':.99,'job_links':[]}
    await classify_pending(store,AI())
    assert store.job(j1)['status']=='interview' and store.job(j2)['status']=='rejected'
    task=store.one("SELECT * FROM task WHERE kind='interview'")
    assert datetime.fromtimestamp(task['due'],timezone.utc).isoformat()=='2026-11-25T22:00:00+00:00'
    assert store.one("SELECT * FROM task WHERE kind='question'")['job_id'] is None
    assert store.one('SELECT count(*) n FROM message WHERE processed=1')['n']==3
    await classify_pending(store,AI())
    assert store.one('SELECT count(*) n FROM task')['n']==2


@pytest.mark.asyncio
async def test_late_receipt_does_not_reset_assessment_status(store):
    jid,_=store.upsert_job({'company':'Assessment Co','title':'Backend Engineer','status':'applied'})
    class AI:
        category='assessment'
        async def decide(self,*args):
            return {'category':self.category,'job_id':jid,'summary':'Employer update','action':'Review assessment','deadline':None,'confidence':.99,'job_links':[]}
    ai=AI()
    for index,category in enumerate(('assessment','receipt')):
        ai.category=category
        store.execute('INSERT INTO message VALUES(?,?,?,?,?,?,?,?,?,?)',(str(index),'thread','recruiter@example.com',category,'Actual message',now(),None,None,'{}',0))
        await classify_pending(store,ai)
        assert store.job(jid)['status']=='assessment'


@pytest.mark.asyncio
async def test_uncertain_email_is_never_resent(store):
    store.execute('INSERT INTO draft VALUES(?,?,?,?,?,?,?,?,?)',('d1',None,None,'recruiter@example.com','Re: Interview','Tuesday works.','approved',now(),None))
    calls=[]
    def respond(request):
        calls.append(request)
        raise httpx.ReadTimeout('fixture timeout',request=request)
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        gmail=Gmail(store,client)
        with pytest.raises(httpx.ReadTimeout):await gmail.send_draft('d1')
        with pytest.raises(ValueError):await gmail.send_draft('d1')
    assert len(calls)==1
    assert store.one("SELECT state FROM draft WHERE id='d1'")['state']=='uncertain'
    assert store.one("SELECT kind FROM task WHERE dedup_key='draft:d1'")['kind']=='email_uncertain'


@pytest.mark.asyncio
async def test_telegram_pairing_and_notification_only_legacy_buttons(store):
    updates=[];sent=[]
    def respond(request):
        method=request.url.path.rsplit('/',1)[-1];body=json.loads(request.content)
        if method=='getMe':result={'id':7,'username':'fixture_career_bot'}
        elif method=='getUpdates':result=list(updates);updates.clear()
        elif method=='sendMessage':sent.append(body);result={'message_id':1}
        elif method=='answerCallbackQuery':result=True
        else:raise AssertionError(method)
        return httpx.Response(200,json={'ok':True,'result':result})
    store.set('preferences',Preferences(paused=False,telegram_digest=False).model_dump())
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        telegram=Telegram(store,client)
        link=await telegram.connect('fixture-token');code=store.secret('telegram_pair')['code'];assert code in link['url']
        updates.append({'update_id':1,'message':{'chat':{'id':99,'type':'group'},'text':'/start '+code}})
        await telegram.poll();assert store.get('telegram_chat') is None
        updates.append({'update_id':2,'message':{'chat':{'id':42,'type':'private'},'text':'/start '+code}})
        await telegram.tick();assert store.get('telegram_chat')==42 and sent[0]['chat_id']==42
        updates.append({'update_id':3,'callback_query':{'id':'a','message':{'chat':{'id':99}},'data':'pause'}})
        await telegram.poll();assert not store.get('preferences')['paused']
        updates.append({'update_id':4,'callback_query':{'id':'b','message':{'chat':{'id':42}},'data':'pause'}})
        await telegram.poll();assert not store.get('preferences')['paused']
        assert store.get('telegram_offset')==5
        deadline=now()+3600
        tid=store.task('interview','Pick a time','Reply to recruiter',due=deadline,priority=1)
        updates.append({'update_id':5,'callback_query':{'id':'c','message':{'chat':{'id':42}},'data':'snooze:'+tid}})
        await telegram.tick()
        task=store.one('SELECT due,details FROM task WHERE id=?',(tid,))
        assert task['due']==deadline
        assert 'snoozed_until' not in json.loads(task['details'])
        assert store.one('SELECT id FROM delivery WHERE dedup_key=?',('task:'+tid,))
        assert all('reply_markup' not in item for item in sent)
        store.snooze_task(tid,now()-1)
        await telegram.tick()
        assert store.one('SELECT state FROM delivery WHERE dedup_key=?',('task:'+tid,))['state']=='sent'

@pytest.mark.asyncio
async def test_people_research_is_not_blocked_by_or_counted_toward_daily_call_cap(store):
    from app.workflow import capacity
    store.set('preferences',Preferences(provider='api_only',model_api='fixture',daily_model_call_limit=1).model_dump())
    store.secret('openai_key','fixture')
    ai=AI(store);ai.api=AsyncMock(return_value=({'ok':True},{'input_tokens':1,'output_tokens':1}))
    await ai.decide('research','',{},{});await ai.decide('research','',{}, {})
    assert capacity(store)['calls']==0
    await ai.decide('application','',{},{});assert capacity(store)['calls']==1
    await ai.decide('research','',{},{});assert capacity(store)['calls']==1
    with pytest.raises(DailyLimitReached):await ai.decide('application','',{}, {})
    assert store.one('SELECT count(*) n FROM usage')['n']==4

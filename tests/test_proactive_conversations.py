import base64
from datetime import datetime
from zoneinfo import ZoneInfo

import httpx
import pytest

from app import contact_email
from app.mail import Gmail
from app.proactive import conversations as conv
from app.store import Store


@pytest.fixture
def store(tmp_path,monkeypatch):
    s = Store(tmp_path)
    start = datetime(2026,3,8,23,59,tzinfo=ZoneInfo('America/New_York')).timestamp()
    monkeypatch.setattr(conv,'now',lambda:start)
    s.execute("INSERT INTO network_session(id,state,goal,created_at) VALUES('s','finished',50,?)",(start,))
    return s


def pick(s,pid='p',address='ada@example.org',method='email'):
    s.execute("INSERT INTO person(id,url,name,created_at,updated_at) VALUES(?,?,?,1,1)",
              (pid,'https://example.org/'+pid,pid))
    s.execute("""INSERT INTO network_pick(person_id,session_id,score,category,affiliations,method,
             audience,why,initial,followup,subject,linkedin,created_at,updated_at)
             VALUES(?,'s',87,'Data','["Alumni"]',?,'relationship','Builds tools','Hi','Checking back',
                    'Data tools','Hello',1,1)""",(pid,method))
    if address:
        contact_email.save(s,pid,dict(address=address,quote='Public',source_url='https://example.org'))


def stage(s,pid='p'):
    return s.one('SELECT * FROM network_status WHERE person_id=?',(pid,))


def mark(s,status,pid='p',**kwargs):
    with s.connect(True) as db:
        conv.record(db,pid,status,**kwargs)


def test_metrics_count_real_messages_and_keep_the_sent_text(store,monkeypatch):
    pick(store)
    pick(store,'q',None,'connect')
    assert conv.analytics(store)['ready']==2
    store.set('networking_settings',{'reminder_days':3})
    sent = conv.now()
    mark(store,'contacted',subject='Data projects',message='Edited note')
    mark(store,'contacted')
    store.execute("UPDATE network_pick SET initial='New draft'")
    assert conv.history(store,'p')[0]['message']=='Edited note'
    assert stage(store)['due_at']==sent+3*86400
    assert conv.analytics(store)['weekly']==1
    monkeypatch.setattr(conv,'now',lambda:sent+120)
    assert conv.analytics(store)['weekly']==0
    monkeypatch.setattr(conv,'now',lambda:sent+4*86400)
    mark(store,'followed_up')
    assert stage(store)['last_contact_at']==conv.now()
    assert stage(store)['due_at'] is None
    with pytest.raises(ValueError): mark(store,'followed_up')
    mark(store,'contacted','q')
    assert conv.history(store,'q')[0]['message']=='Hello'
    for status in ('replied','scheduled','completed','opportunity','closed'):
        mark(store,status)
        assert stage(store)['status']==status
        assert stage(store)['due_at'] is None
        with pytest.raises(ValueError): mark(store,'followed_up')
    totals = conv.analytics(store)
    assert totals['weekly']==2 and totals['contacted']==2 and totals['ready']==0
    assert totals['conversations']==totals['completed']==totals['opportunities']==totals['replied']==1
    assert totals['response_rate']==50
    assert totals['breakdown']['method']==[dict(label='connect',total=1,replied=0),dict(label='email',total=1,replied=1)]
    for dim in ('affiliation','score','category'):
        assert totals['breakdown'][dim][0]['total']==2 and totals['breakdown'][dim][0]['replied']==1


def test_job_and_networking_share_status_without_releasing_a_hold(store):
    pick(store)
    jid,_ = store.upsert_job({'company':'Example','title':'Engineer'})
    store.execute("INSERT INTO job_person(job_id,person_id) VALUES(?,'p')",(jid,))
    store.execute("INSERT INTO networking_job(job_id,state,fingerprint,updated_at) VALUES(?,'held','fit',1)",(jid,))
    mark(store,'skipped')
    assert store.one("SELECT status FROM person")['status']=='to_contact'
    assert stage(store)['status']=='skipped'
    mark(store,'contacted',channel='job')
    mark(store,'contacted')
    assert stage(store)['status']=='contacted' and stage(store)['due_at']==conv.now()+7*86400
    stats=conv.analytics(store)
    assert stats['weekly']==0 and stats['contacted']==1 and stats['replied']==0
    mark(store,'replied',channel='job')
    stats=conv.analytics(store)
    assert stats['replied']==1 and stats['conversations']==0
    mark(store,'conversation',channel='job')
    assert stage(store)['status']=='scheduled'
    mark(store,'completed')
    assert store.one("SELECT status FROM person")['status']=='conversation'
    with pytest.raises(ValueError): mark(store,'to_contact',channel='job')
    with pytest.raises(ValueError): mark(store,'contacted')
    assert store.one("SELECT state FROM networking_job")['state']=='held'
    assert len(conv.history(store,'p'))==5
    stats=conv.analytics(store)
    assert stats['contacted']==stats['replied']==stats['conversations']==stats['completed']==1


def test_existing_contacts_share_one_reminder_after_reopening(store,monkeypatch):
    pick(store)
    mark(store,'contacted',channel='job')
    stamp = conv.now()
    with store.connect(True) as db:
        db.execute('DROP VIEW network_status')
        db.execute('CREATE VIEW network_status AS SELECT id person_id,NULL due_at FROM person')
    reopened = Store(store.root)
    assert stage(reopened)['due_at']==stamp+7*86400
    assert len(conv.history(reopened,'p'))==1
    monkeypatch.setattr(conv,'now',lambda:stamp+7*86400)
    assert conv.analytics(reopened)['due']==1
    mark(reopened,'followed_up',channel='job')
    assert stage(reopened)['status']=='contacted' and stage(reopened)['due_at'] is None
    with pytest.raises(ValueError): mark(reopened,'followed_up')
    assert [e['status'] for e in conv.history(reopened,'p')]==['followed_up','contacted']
    assert conv.analytics(reopened)['due']==0


@pytest.mark.asyncio
async def test_gmail_only_links_reliable_replies_and_preserves_calendar_progress(store):
    pick(store)
    mark(store,'contacted')
    stamp = int(conv.now()+75)
    messages = {}
    def incoming(mid,at=stamp,**overrides):
        headers = {'From':'Ada Example <ADA@example.org>','Subject':'Re: Data tools',**overrides}
        messages[mid] = {'id':mid,'threadId':'thread','internalDate':str(at*1000),'labelIds':['INBOX'],
                         'payload':{'headers':[{'name':k,'value':v} for k,v in headers.items()],
                                    'mimeType':'text/plain','body':{'data':base64.urlsafe_b64encode(b'Yes').decode()}}}
    def mailbox(request):
        assert request.method=='GET'
        key=request.url.path.rsplit('/',1)[-1]
        if key=='history':
            data={'historyId':'10','history':[{'messagesAdded':[{'message':{'id':m}} for m in messages]}]}
        else:
            data=messages[key]
        return httpx.Response(200,json=data)
    store.set('gmail_history','9')
    store.set('profile',{'email':'self@example.org'})
    store.set('gmail_email','self@example.org')
    store.secret('gmail_tokens',{'access_token':'fixture','expires_at':10**10})
    async with httpx.AsyncClient(transport=httpx.MockTransport(mailbox)) as client:
        gmail=Gmail(store,client)
        incoming('early',at=stamp-100)
        incoming('unrelated',Subject='Re: Interview availability')
        incoming('no-reply-header',Subject='Data tools')
        incoming('auto',**{'Auto-Submitted':'auto-replied'})
        incoming('different',From='ada@example.org.fake.test')
        incoming('mixed',From='ada@example.org, another@example.org')
        incoming('spoof',**{'Authentication-Results':'mx.example.org; dmarc=fail'})
        await gmail.sync()
        assert stage(store)['status']=='contacted' and stage(store)['due_at']
        incoming('right')
        await gmail.sync()
        await gmail.sync()
        assert stage(store)['status']=='replied' and stage(store)['due_at'] is None
        assert len(conv.history(store,'p'))==2
        assert conv.history(store,'p')[0]['message']=='Yes'
        mark(store,'completed')
        incoming('later',at=stamp+120,Subject='Data tools',**{'In-Reply-To':'<test>'})
        await gmail.sync()
        assert stage(store)['status']=='completed' and len(conv.history(store,'p'))==4
        pick(store,'q')
        incoming('shared')
        await gmail.sync()
        assert not conv.history(store,'q') and len(conv.history(store,'p'))==4
        assert conv.analytics(store)['replied']==1
    assert store.one('SELECT count(*) n FROM message WHERE job_id IS NULL AND processed=0')['n']==len(messages)
    assert not store.one('SELECT 1 FROM delivery') and not store.one('SELECT 1 FROM draft')


def test_multiple_batches_exceed_weekly_target_and_report_without_changing_preferences(store):
    store.set('networking_settings',{'reminder_days':9})
    with store.connect(True) as db:
        db.executemany("INSERT INTO network_session(id,state,goal,created_at) VALUES(?,'finished',50,1)",
                       [('s1',),('s2',),('s3',)])
        for i in range(105):
            pid = str(i)
            db.execute("INSERT INTO person(id,url,name,created_at,updated_at) VALUES(?,?,?,1,1)",
                       (pid,'https://example.org/'+pid,pid))
            db.execute("""INSERT INTO network_pick(person_id,session_id,score,category,affiliations,method,
                          audience,why,initial,followup,subject,linkedin,created_at,updated_at)
                          VALUES(?,?,100,?,'[]','direct','relationship','Builds tools','Hi','Checking back',
                                 'Data tools','Hello',1,1)""",(pid,'s'+str(i//50+1),'Data' if i<50 else 'AI'))
            conv.record(db,pid,'contacted')
            if i<25:
                conv.record(db,pid,'replied')
    stats = conv.analytics(store)
    assert stats['weekly']==stats['contacted']==105
    assert stats['response_rate']==23.8 and stats['replied']==25
    assert stats['breakdown']['score']==[dict(label='90–100',total=105,replied=25)]
    assert '25 of 50' in stats['recommendation'] and 'Data' in stats['recommendation']
    assert store.get('networking_settings')=={'reminder_days':9}

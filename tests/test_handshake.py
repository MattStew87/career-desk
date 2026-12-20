"""Alert ingestion with synthetic mail, no live browser or inbox."""
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app import discovery, mail, sessions
from app.job_import import browser_posting, existing_job, import_posting
from app.job_links import posting_url
from app.research_access import ResearchUnavailable
from app.store import now
from test_core import store
from test_daily_sessions import setup

SENDER='Handshake <jobs@notifications.joinhandshake.com>'
JOB='https://school.joinhandshake.com/stu/jobs/123456'
LINK='https://www.linkedin.com/jobs/view/7654321'


def public_job(monkeypatch,title):
    async def fetch(url,*,allow_url,**kwargs):
        assert allow_url(url) and not allow_url(url+'9')
        assert not allow_url('https://example.org/jobs/123456')
        data={'@type':'JobPosting','title':title,'hiringOrganization':{'name':'Sample Labs'},
              'description':'Build data pipelines. '*10}
        return SimpleNamespace(url=url,text='<script type="application/ld+json">'+json.dumps(data)+'</script>')
    monkeypatch.setattr(discovery,'fetch',fetch)


def add(store,mid,body,subject='New jobs for you',sender=SENDER):
    store.execute('INSERT INTO message VALUES(?,?,?,?,?,?,?,?,?,?)',
                  (mid,'thread',sender,subject,body,now(),None,None,'{}',0))


@pytest.mark.asyncio
async def test_handshake_alert_only_enters_next_session_once(store,monkeypatch):
    setup(store)
    add(store,'one',f'Data Engineer at Sample Labs\n{JOB}?tracking=123')
    add(store,'two',f'Employer: Sample Labs\nhttps://app.joinhandshake.com/jobs/123456?ref=4')
    ai=SimpleNamespace(decide=AsyncMock())
    await mail.classify_pending(store,ai)
    ai.decide.assert_not_called()
    assert store.rows("SELECT name,source FROM company_lead")==[dict(name='Sample Labs',source='Handshake')]
    assert store.one("SELECT count(*) n FROM message WHERE category='job_alert' AND processed=1")['n']==2
    assert store.one("SELECT count(*) n FROM run WHERE kind='import'")['n']==1
    assert not store.claim(('import',))
    sessions.action(store,'start',{'id':None})
    run=store.claim(('import',))
    payload=json.loads(run['payload'])
    assert payload['posting_key']=='handshake:123456'
    url=posting_url(payload['url'])
    assert '?' not in url
    public_job(monkeypatch,'Data Engineer')
    jid=await import_posting(store,None,payload)
    assert jid and existing_job(store,JOB)==jid
    assert store.one("SELECT 1 FROM batch_item WHERE job_id=? AND approved=0",(jid,))
    assert not store.one("SELECT 1 FROM run WHERE kind='apply'")


@pytest.mark.parametrize('subject,sender',[
    ('Your application was received',SENDER),('Welcome to Handshake',SENDER),
    ('Your new job alert is active',SENDER),('Verify your email',SENDER),
    ('Job matches','alerts@joinhandshake.com.evil.test'),
    ('Job alerts','alerts@notjoinhandshake.com')])
def test_handshake_does_not_swallow_receipts_or_promotions(store,subject,sender):
    add(store,'msg',JOB,subject,sender)
    mail.classify_known_mail(store)
    assert not store.one("SELECT 1 FROM message WHERE category='job_alert'")
    assert not store.one('SELECT 1 FROM run')


@pytest.mark.asyncio
async def test_handshake_opaque_links_can_only_stage_verbatim_employers(store):
    body='Sample Labs seeks a Data Engineer. https://click.joinhandshake.com/opaque\n'+JOB+'/apply'
    add(store,'msg',body,'Opportunities for you')
    result=dict(category='job_alert',alert_employers=['Sample Labs','Invented','Handshake'],
                job_links=[JOB,JOB+'/apply'],job_id=None)
    await mail.classify_pending(store,SimpleNamespace(decide=AsyncMock(return_value=result)))
    assert store.rows('SELECT name FROM company_lead')==[{'name':'Sample Labs'}]
    assert not store.one('SELECT 1 FROM run')


def test_linkedin_native_alerts_do_not_queue_each_tracking_variant(store):
    for i,path in enumerate(('comm/jobs/view/7654321/', 'jobs/view/7654321')):
        add(store,str(i),f'View job: https://www.linkedin.com/{path}?refId={i}',
            'Data Engineer – new opportunities','LinkedIn <jobs-noreply@linkedin.com>')
    mail.classify_known_mail(store)
    assert store.one("SELECT count(*) n FROM message WHERE category='job_alert'")['n']==2
    assert store.rows("SELECT json_extract(payload,'$.posting_key') k FROM run WHERE kind='import'")==[dict(k='linkedin:7654321')]


def test_linkedin_uses_visible_job_details_without_promoting_navigation():
    page={'url':LINK,'title':'(3) Data Engineer | Sample Labs | LinkedIn',
          'text':'Home and navigation. '*12+'\nAbout the job\n'+'Build pipelines. '*12+'\nAbout the company\nOther roles.'}
    job,_=browser_posting(page)
    assert (job['title'],job['company'])==('Data Engineer','Sample Labs')
    assert job['description'].startswith('Build pipelines') and 'Other roles' not in job['description']
    page['text']='Home and navigation. '*12
    with pytest.raises(ResearchUnavailable):browser_posting(page)


def test_restage_direct_alerts_once_preserving_caps_and_gates(store):
    from app.alert_import import restage_recent
    setup(store)
    links=[LINK+str(i) for i in range(6)]
    add(store,'digest','\n'.join('View job: '+url for url in links),sender='jobs-noreply@linkedin.com')
    store.execute("UPDATE message SET category='job_alert',processed=1")
    for i in (1,2,3,4):
        rid=store.enqueue('import',payload={'url':links[i],'message_id':'digest'})
        if i==4:continue
        store.finish(rid,'failed','Posting import: The job page did not expose a reliable title, employer and full description' if i!=3 else 'Access denied')
        store.execute("UPDATE run SET attempts=? WHERE id=?",(3 if i==2 else 1,rid))
    store.upsert_job({'url':links[5],'title':'Engineer','company':'Example','status':'applied','submission_state':'confirmed_manual'})
    assert restage_recent(store)=={'LinkedIn':2}
    assert store.one("SELECT count(*) n FROM run WHERE kind='import'")['n']==4
    assert restage_recent(store,apply=True)=={'LinkedIn':2}
    assert not store.claim(('import',))
    staged=store.rows("SELECT * FROM run WHERE kind='import' AND json_extract(payload,'$.alert_revision')=2")
    assert sorted(json.loads(r['payload'])['url'] for r in staged)==links[:2]
    for run in staged:store.finish(run['id'],'failed','Posting import: The job page did not expose a reliable title')
    assert restage_recent(store,apply=True)=={}


@pytest.mark.asyncio
async def test_handshake_multipart_alternative_is_processed_without_model(store):
    from test_alert_inbox import part
    import httpx
    setup(store)
    store.set('profile',{'email':'test@example.com'})
    store.set('gmail_email','test@example.com')
    store.set('gmail_history','1')
    payload={'headers':[{'name':'From','value':SENDER},{'name':'Subject','value':'Jobs for you'}],
             'parts':[part('text/plain','See your Handshake digest'),
                      part('text/html',f'<a href="{JOB}?ref=21">Data Engineer at Sample Labs</a>')]}
    async def get(method,path,**kwargs):
        assert method=='GET'
        if path=='/history':
            data={'historyId':'2','history':[{'messagesAdded':[{'message':{'id':'new'}}]}]}
        else:
            assert path=='/messages/new'
            data={'payload':payload,'internalDate':int(now()*1000)}
        return httpx.Response(200,json=data,request=httpx.Request('GET','https://example.org/'))
    gmail=mail.Gmail(store)
    gmail.request=get
    await gmail.sync()
    mail.classify_known_mail(store)
    assert store.one("SELECT 1 FROM message WHERE category='job_alert' AND processed=1")
    assert store.one("SELECT 1 FROM run WHERE kind='import' AND json_extract(payload,'$.posting_key')='handshake:123456'")


@pytest.mark.asyncio
async def test_handshake_rejects_a_different_job_after_redirect(store,monkeypatch):
    store.set('research_browser_mode','research')
    monkeypatch.setattr(discovery,'fetch',AsyncMock(side_effect=ValueError()))
    page={'url':JOB+'99','job_data':dict(title='Data Engineer',company='Sample Labs',description='Data pipelines. '*12)}
    with pytest.raises(ResearchUnavailable):
        await import_posting(store,None,{'url':JOB},reader=AsyncMock(return_value=page))
    assert not store.one('SELECT 1 FROM job')


def test_same_link_in_later_digest_does_not_restart_exhausted_failure(store):
    rid=store.enqueue('import',payload={'url':LINK,'posting_key':'linkedin:7654321','alert_revision':2})
    store.finish(rid,'failed','Posting import: The job page did not expose a reliable company')
    store.execute("UPDATE run SET attempts=3 WHERE id=?",(rid,))
    add(store,'repeat',f'View job: {LINK}?ref=2',sender='jobs-noreply@linkedin.com')
    mail.classify_known_mail(store)
    assert not store.one("SELECT 1 FROM run WHERE state='queued'")


@pytest.mark.asyncio
async def test_alert_exclusion_happens_before_pool_or_grading(store,monkeypatch):
    setup(store)
    add(store,'digest',JOB)
    mail.classify_known_mail(store)
    sessions.action(store,'start',{'id':None})
    run=store.claim(('import',))
    public_job(monkeypatch,'Senior Data Engineer')
    assert not await import_posting(store,None,json.loads(run['payload']))
    assert not store.one("SELECT 1 FROM run WHERE kind='evaluate'")
    assert not store.one("SELECT 1 FROM batch_item")
    assert store.one("SELECT 1 FROM research_listing WHERE state='role_excluded'")


def test_reconnect_keeps_the_original_attempt_limit():
    from app.job_import import recoverable_import_site
    assert recoverable_import_site({'url':LINK,'previous_attempts':1},'Sign-in required',1)=='linkedin'
    assert recoverable_import_site({'url':LINK,'previous_attempts':2},'Sign-in required',1) is None


@pytest.mark.asyncio
async def test_linkedin_page_can_recover_matching_employer_from_same_email_card(store):
    sender='LinkedIn <jobs-noreply@linkedin.com>'
    add(store,'one','Your job alert\n\nData Engineer\nSample Labs\nBoston, MA\nView job: '+LINK+
        '\n------\nData Engineer\nWrong Employer\nRemote\nView job: '+LINK+'1',sender=sender)
    store.set('research_browser_mode','research')
    page={'url':LINK,'job_data':dict(title='Data Engineer',description='Build pipelines. '*10)}
    jid=await import_posting(store,None,{'url':LINK,'message_id':'one'},reader=AsyncMock(return_value=page))
    assert store.job(jid)['company']=='Sample Labs'
    page['url']=LINK+'1'
    page['job_data']['title']='Different title'
    with pytest.raises(ResearchUnavailable):
        await import_posting(store,None,{'url':LINK+'1','message_id':'one'},reader=AsyncMock(return_value=page))


@pytest.mark.asyncio
async def test_handshake_rendered_posting_prefers_matching_employer_link(store,monkeypatch):
    store.set('research_browser_mode','research')
    ats='https://job-boards.greenhouse.io/example/jobs/123456'
    job=dict(title='Data Engineer',company='Sample Labs',description='Build pipelines. '*12)
    page={'url':JOB,'job_data':job,'links':[{'url':ats,'label':'Apply on company site'}]}
    monkeypatch.setattr(discovery,'import_url',AsyncMock(side_effect=[ValueError(),dict(job,url=ats,apply_url=ats)]))
    jid=await import_posting(store,None,{'url':JOB},reader=AsyncMock(return_value=page))
    assert store.job(jid)['apply_url']==ats
    assert existing_job(store,JOB)==jid


@pytest.mark.asyncio
async def test_unresolved_builtin_does_not_reach_the_pool(store,monkeypatch):
    setup(store)
    sessions.action(store,'start',{'id':None})
    url='https://builtin.com/job/example/123'
    job=dict(title='Data Engineer',company='Sample Labs',url=url,apply_url=url,
             description='Build pipelines. '*12)
    monkeypatch.setattr(discovery,'import_url',AsyncMock(return_value=job))
    with pytest.raises(ResearchUnavailable,match='Built In'):
        await import_posting(store,None,{'url':url,'source':'research'})
    assert not store.one("SELECT 1 FROM run WHERE kind='evaluate'")
    assert not store.one("SELECT 1 FROM batch_item")

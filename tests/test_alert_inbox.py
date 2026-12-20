"""Synthetic Gmail, a paused batch and a verified job link. Never use a live account."""
import base64
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from app import company_boards, discovery, mail, sessions
from app.job_import import import_posting
from app.store import now
from test_core import store
from test_daily_sessions import setup

JOB='https://job-boards.greenhouse.io/example/jobs/1234567'
SENDER='Wellfound <alerts@hi.wellfound.com>'


def part(kind,value):
    return {'mimeType':kind,'body':{'data':base64.urlsafe_b64encode(value.encode()).decode()}}


@pytest.mark.asyncio
async def test_wellfound_multipart_to_next_session(store,monkeypatch):
    setup(store)
    store.set('profile',{'email':'test@example.com'})
    store.set('gmail_email','test@example.com')
    store.set('gmail_history','1')
    address='https://wellfound.com/company/sample/jobs'
    html=f'<p><a href="{address}">Sample</a></p><p><a href="{JOB}">Data Engineer</a></p>'
    payload={'headers':[{'name':'From','value':SENDER},{'name':'Subject','value':'Your daily job alert'}],
             'parts':[part('text/plain','View your job alert'),part('text/html',html)]}
    async def request(method,path,**kwargs):
        assert method=='GET'
        if path=='/history':
            data={'historyId':'2','history':[{'messagesAdded':[{'message':{'id':i}} for i in ('first','repeat')]}]}
        else:
            assert path in ('/messages/first','/messages/repeat')
            data={'payload':payload,'internalDate':int(now()*1000)}
        return httpx.Response(200,json=data,request=httpx.Request('GET','https://example.org/'))
    gmail=mail.Gmail(store)
    gmail.request=request
    await gmail.sync()
    ai=SimpleNamespace(decide=AsyncMock())
    await mail.classify_pending(store,ai)
    await mail.classify_pending(store,ai)
    ai.decide.assert_not_called()
    assert store.one("SELECT count(*) n FROM message WHERE category='job_alert' AND processed=1")['n']==2
    assert store.one("SELECT count(*) n FROM company_lead WHERE lower(name)='sample' AND source='Wellfound'")['n']==1
    assert store.one("SELECT count(*) n FROM run WHERE kind='import'")['n']==1
    assert not store.claim(('import',)) and not store.one('SELECT 1 FROM job')
    sessions.action(store,'start',{'id':None})
    company_boards.schedule(store)
    assert store.one("SELECT 1 FROM run WHERE kind='company_board' AND lower(json_extract(payload,'$.company'))='sample'")
    run=store.claim(('import',))
    posting=dict(title='Data Engineer',company='Example',url=JOB,apply_url=JOB,location='Remote US',
                 description='Build production data pipelines.',external_key=discovery.job_key(JOB))
    monkeypatch.setattr(discovery,'import_url',AsyncMock(return_value=posting))
    jid=await import_posting(store,None,json.loads(run['payload']))
    discovery.import_url.assert_awaited_once_with(JOB)
    assert store.one('SELECT 1 FROM batch_item WHERE job_id=? AND approved=0',(jid,))
    assert store.one("SELECT 1 FROM run WHERE kind='evaluate' AND job_id=?",(jid,))
    assert not store.one("SELECT 1 FROM run WHERE kind='apply'")


@pytest.mark.asyncio
async def test_opaque_wellfound_alert_extracts_only_visible_employers(store):
    body='Wellfound · Sample Labs is hiring a Data Engineer. https://links.wellfound.com/s/c/Hidden'
    store.execute('INSERT INTO message VALUES(?,?,?,?,?,?,?,?,?,?)',
                  ('msg','thread',SENDER,'Your recommended opportunities',body,now(),None,None,'{}',0))
    result=dict(category='job_alert',alert_employers=['Sample Labs','Invented','Hidden','Wellfound'],
                job_links=[JOB,'https://links.wellfound.com/s/c/Hidden'],job_id=None)
    await mail.classify_pending(store,SimpleNamespace(decide=AsyncMock(return_value=result)))
    assert store.rows('SELECT name FROM company_lead')==[{'name':'Sample Labs'}]
    assert not store.one('SELECT 1 FROM run')


def test_disabled_and_special_board_links_stay_out(store):
    store.execute("INSERT INTO source(id,kind,name,locator,enabled) VALUES('old','greenhouse','Example','example',0)")
    body=JOB+'\nhttps://wellfound.com/company/saic/jobs\nhttps://job-boards.greenhouse.io/saic/jobs/2345678'
    store.execute('INSERT INTO message VALUES(?,?,?,?,?,?,?,?,?,?)',
                  ('m','t',SENDER,'Your daily job alert',body,now(),None,None,'{}',0))
    mail.classify_known_mail(store)
    assert store.one("SELECT 1 FROM message WHERE category='job_alert'")
    assert not store.one("SELECT 1 FROM company_lead WHERE lower(name)='saic'")
    assert not store.one('SELECT 1 FROM run')


@pytest.mark.asyncio
async def test_tracking_only_alert_never_becomes_a_job(store):
    url='https://links.wellfound.com/s/c/opaque'
    store.execute('INSERT INTO message VALUES(?,?,?,?,?,?,?,?,?,?)',
                  ('opaque','t',SENDER,'Your job matches',url,now(),None,None,'{}',0))
    result=dict(category='job_alert',alert_employers=[],job_links=[url],job_id=None)
    await mail.classify_pending(store,SimpleNamespace(decide=AsyncMock(return_value=result)))
    msg=store.one("SELECT * FROM message WHERE id='opaque'")
    assert msg['processed'] and 'No verified employer' in json.loads(msg['details'])['summary']
    assert not store.one('SELECT 1 FROM run') and not store.one('SELECT 1 FROM company_lead')

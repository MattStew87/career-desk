import io
import json

import pytest
from PIL import Image
from test_core import client
from test_daily_sessions import posting, setup


def photo(fmt='PNG'):
    data=io.BytesIO()
    image=Image.new('RGB',(45,22),'white')
    exif=Image.Exif()
    exif[270]='Private note'
    image.save(data,format=fmt,exif=exif)
    return data.getvalue()


@pytest.fixture
def issue(client):
    s=client.app.state.store
    jid,_=s.upsert_job(dict(posting(2),status='needs_you'))
    setup(s)
    return s,jid,f'/api/jobs/{jid}'


def upload(client,url,data,previous=''):
    return client.post(url+'/screenshot',files={'file':('../../unsafe.png',data,'image/png')},
                       data={'previous':previous})


def test_preserve_and_confirm_screenshot(client,issue):
    s,jid,url=issue
    s.set('last_screen:'+jid,{'path':'evidence/original.png'})
    assert upload(client,url,photo('JPEG')).is_success
    progress=client.get(url).json()['progress']
    assert progress['last_screen']['path']=='evidence/original.png'
    first=progress['manual_screen']['path']
    assert s.job(jid)['submission_state']=='none'
    assert upload(client,url,photo()).status_code==400
    assert upload(client,url,photo('WEBP'),first).is_success
    current=client.get(url).json()['progress']['manual_screen']['path']
    assert current!=first
    for path in [first,current]:
        saved=client.get('/api/'+path)
        with Image.open(io.BytesIO(saved.content)) as img:
            assert img.format=='PNG' and not img.getexif()
        assert (s.root/path).stat().st_mode & 0o077 == 0
    for invalid in [first,'evidence/original.png','../fake.png']:
        assert client.post(url+'/reported',json={'outcome':'received','screenshot':invalid}).status_code==400
    assert client.post(url+'/reported',json={'outcome':'received','screenshot':current}).is_success
    assert s.job(jid)['submission_state']=='confirmed_manual'
    assert client.get(url).json()['progress']['manual_screen']['path']==current
    assert json.loads(s.one("SELECT details FROM event WHERE kind='reconciled'")['details'])['screenshot']==current
    assert upload(client,url,photo(),current).is_success
    assert json.loads(s.one("SELECT details FROM event WHERE kind='reconciled'")['details'])['screenshot']==current


def test_screenshot_is_optional_evidence(client,issue):
    s,jid,url=issue
    assert upload(client,url,photo()).is_success
    assert client.post(url+'/reported',json={'outcome':'pending'}).is_success
    current=client.get(url).json()['progress']['manual_screen']['path']
    assert current and s.job(jid)['submission_state']=='pending'
    assert upload(client,url,photo(),current).is_success
    assert s.job(jid)['submission_state']=='pending'


def test_receipt_before_manual_report_keeps_evidence_editable(client,issue):
    s,jid,url=issue
    s.update_job(jid,status='applied',submission_state='confirmed')
    assert not client.get(url).json()['reported_manually']
    assert upload(client,url,photo()).is_success
    assert not upload(client,url,photo()).is_success
    used={'question':'Preferred hours?','answer':'Mornings'}
    assert client.post(url+'/record-answer',json=used).is_success
    assert not client.post(url+'/reported',json={'outcome':'pending'}).is_success
    detail=client.get(url).json()
    assert detail['progress']['manual_screen'] and detail['answers'][used['question']]['value']=='Mornings'
    assert (detail['status'],detail['submission_state'])==('applied','confirmed')
    assert not s.rows("SELECT * FROM run WHERE kind='apply'")


def test_reject_unsafe_uploads_and_changed_applications(client,issue):
    s,jid,url=issue
    for data in [b'invalid',photo()[:40],b'x'*(10*1024*1024+1)]:
        assert upload(client,url,data).status_code==400
    s.update_job(jid,status='matched')
    assert upload(client,url,photo()).status_code==400
    s.update_job(jid,status='needs_you',archived=1)
    assert upload(client,url,photo()).status_code==400
    s.update_job(jid,archived=0)
    s.execute("INSERT INTO run(id,kind,state,job_id,created_at,updated_at,available_at) VALUES('busy','apply','running',?,0,0,0)",(jid,))
    assert upload(client,url,photo()).status_code==400
    assert not list((s.root/'evidence').iterdir())

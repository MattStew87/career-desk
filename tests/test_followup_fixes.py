import json
from pathlib import Path
from app.store import Store,now,dump
from app.mail import merge_booking_reminders
from app import networking as n,workflow


def test_booking_reminders_merge_exact_identity_and_keep_sources(tmp_path):
    s=Store(tmp_path)
    for i,due in enumerate((2000,2000,3000)):
        mid='email'+str(i)
        s.execute('INSERT INTO message VALUES(?,?,?,?,?,?,?,?,?,?)',(mid,mid,'recruiter@example.com','Call','Booking ID\nBKNG-EXAMPLE',now(),None,'interview','{}',1))
        s.task('interview','Attend the call','Confirmed call',key=mid,due=due,details={'message_id':mid})
    merge_booking_reminders(s)
    rows=s.rows("SELECT * FROM task WHERE state='open'")
    assert len(rows)==2
    merged=next(r for r in rows if r['due']==2000)
    assert set(json.loads(merged['details'])['message_ids'])=={'email0','email1'}
    assert len(s.rows('SELECT * FROM message'))==3
    assert len(s.rows("SELECT * FROM event WHERE kind='reminder_merged'"))==1
    merge_booking_reminders(s)
    assert len(s.rows("SELECT * FROM task WHERE state='open'"))==2


def test_application_answer_stays_visible_while_research_queued(tmp_path):
    s=Store(tmp_path);s.set('networking_installed',True)
    jid,_=s.upsert_job({'company':'Example','title':'Engineer','status':'needs_you'})
    s.update_job(jid,fit={'decision':'match'});n.ensure(s,jid)
    s.task('browser','Answer needed','Question',jid,details={'question':'Your experience?'})
    group=s.one(f'SELECT {workflow.GROUP_SQL} g FROM job j WHERE id=?',(jid,))['g']
    assert group=='needs_input'
    assert not n.ensure(s,jid)
    assert n.job_info(s,jid)['research']['state']=='pending'

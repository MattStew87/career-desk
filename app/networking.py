"""Local networking records and the non-bypassable pre-application gate."""
from __future__ import annotations
import hashlib,json
from urllib.parse import urlsplit
from pydantic import BaseModel,Field
from .store import uid,now,dump
from .net import canonical_url
from . import saic_review

class NetworkingSettings(BaseModel):
    alumni_school: str=Field('',max_length=120)
    job_people: int=Field(5,ge=1,le=5)
    job_pages: int=Field(40,ge=1,le=50)
    job_seconds: int=Field(300,ge=30,le=900)
    min_job_score: int=Field(80,ge=1,le=100)
    reminder_days: int=Field(7,ge=1,le=60)
    sign_in_alerts: bool=True

SCHEMA='''
CREATE TABLE IF NOT EXISTS research_listing(url TEXT PRIMARY KEY,title TEXT NOT NULL,source TEXT NOT NULL,external_url TEXT NOT NULL DEFAULT '',job_id TEXT REFERENCES job(id),state TEXT NOT NULL DEFAULT 'needs_external_link',checked_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS person(id TEXT PRIMARY KEY,name TEXT NOT NULL,role TEXT NOT NULL DEFAULT '',company TEXT NOT NULL DEFAULT '',url TEXT NOT NULL UNIQUE,reason TEXT NOT NULL DEFAULT '',angle TEXT NOT NULL DEFAULT '',status TEXT NOT NULL DEFAULT 'to_contact',notes TEXT NOT NULL DEFAULT '',sources TEXT NOT NULL DEFAULT '[]',draft TEXT NOT NULL DEFAULT '',created_at REAL NOT NULL,updated_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS job_person(job_id TEXT NOT NULL REFERENCES job(id),person_id TEXT NOT NULL REFERENCES person(id),reason TEXT NOT NULL DEFAULT '',referral TEXT NOT NULL DEFAULT '',PRIMARY KEY(job_id,person_id));
CREATE INDEX IF NOT EXISTS job_person_by_person ON job_person(person_id,job_id);
CREATE TABLE IF NOT EXISTS networking_job(job_id TEXT PRIMARY KEY REFERENCES job(id),fingerprint TEXT NOT NULL,state TEXT NOT NULL,reason TEXT NOT NULL DEFAULT '',updated_at REAL NOT NULL,held_at REAL,released_at REAL);
CREATE TABLE IF NOT EXISTS research_run(id TEXT PRIMARY KEY,run_key TEXT UNIQUE NOT NULL,job_id TEXT REFERENCES job(id),state TEXT NOT NULL,attempts INTEGER NOT NULL DEFAULT 0,pages INTEGER NOT NULL DEFAULT 0,calls INTEGER NOT NULL DEFAULT 0,people INTEGER NOT NULL DEFAULT 0,available_at REAL NOT NULL,created_at REAL NOT NULL,updated_at REAL NOT NULL,error TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS research_connection(site TEXT PRIMARY KEY,state TEXT NOT NULL DEFAULT 'unknown',reason TEXT NOT NULL DEFAULT '',incident TEXT,last_checked REAL,last_success REAL);
CREATE TABLE IF NOT EXISTS outreach_draft(person_id TEXT NOT NULL REFERENCES person(id),context_key TEXT NOT NULL,text TEXT NOT NULL,updated_at REAL NOT NULL,PRIMARY KEY(person_id,context_key));
'''

def setup(store):
    with store.connect() as c:
        c.executescript(SCHEMA)
        from .contact_email import SCHEMA as EMAIL_SCHEMA
        c.executescript(EMAIL_SCHEMA)
        from .proactive import setup as setup_proactive
        setup_proactive(c)
        if 'seconds' not in {r[1] for r in c.execute('PRAGMA table_info(research_run)')}:
            c.execute('ALTER TABLE research_run ADD COLUMN seconds REAL NOT NULL DEFAULT 0')
        for table,column in [('job_person','priority')]:
            if column not in {r[1] for r in c.execute(f'PRAGMA table_info({table})')}:
                c.execute(f'ALTER TABLE {table} ADD COLUMN {column} INTEGER CHECK({column} BETWEEN 1 AND 5)')

    # Retire the feature without discarding contact notes or research history.
    saved=store.get('networking_settings',{})
    cleaned=NetworkingSettings(**saved).model_dump()
    pending=store.one("SELECT 1 FROM research_run WHERE job_id IS NULL AND run_key NOT LIKE 'jobs:%' AND state IN ('queued','waiting','running')")
    if (saved and saved!=cleaned) or pending:
        store.backup()
        with store.connect(True) as c:
            if saved:c.execute("UPDATE setting SET value=? WHERE key='networking_settings'",(dump(cleaned),))
            c.execute("UPDATE research_run SET state='cancelled',error='Standalone networking retired',updated_at=? WHERE job_id IS NULL AND run_key NOT LIKE 'jobs:%' AND state IN ('queued','waiting','running')",(now(),))

def settings(store):return NetworkingSettings(**store.get('networking_settings',{}))

def fingerprint(job):
    # Rescoring the same role must not repeat successful contact research.
    return hashlib.sha256(dump([job['company'].casefold(),job['title'].casefold()]).encode()).hexdigest()[:24]

def eligible(job):
    return bool(job and not saic_review.belongs(job) and not job['archived'] and job['submission_state']=='none' and job['status'] in ('matched','queued','applying','needs_you') and (job['fit'].get('decision')=='match' or job['fit'].get('manual_approved')))

def referral_key(job):
    if not job:return ''
    from .company_policy import company_key
    key=company_key(job['company'])
    if saic_review.belongs(job):key='saic'
    return key

def referral_label(store,job):
    return store.get('employer_referrals',{}).get(referral_key(job),'')

def referral_min_score(store,job):
    return store.get('employer_referral_min_scores',{}).get(referral_key(job),0)

def referral_score_ready(store,job):
    minimum=referral_min_score(store,job)
    score=job['fit'].get('score')
    return not minimum or type(score) in (int,float) and score>=minimum


def ensure_referral(store,job):
    if saic_review.belongs(job):return False
    label=referral_label(store,job)
    if not label or job['archived'] or job['submission_state']!='none' or job['status'] in ('skipped','rejected','withdrawn','applied','interview','assessment','offer','uncertain'):return False
    minimum=referral_min_score(store,job)
    if not referral_score_ready(store,job):
        score=job['fit'].get('score');graded=type(score) in (int,float)
        reason=f'Fit score {score}/100 is below the {minimum} referral threshold' if graded else f'Awaiting fit grading; minimum {minimum}/100'
        with store.connect(True) as c:
            c.execute("INSERT INTO networking_job(job_id,fingerprint,state,reason,updated_at) VALUES(?,?,?,?,?) ON CONFLICT(job_id) DO UPDATE SET state=excluded.state,reason=excluded.reason,updated_at=excluded.updated_at,held_at=NULL,released_at=NULL",(job['id'],fingerprint(job),'below_threshold' if graded else 'awaiting_score',reason,now()))
            c.execute("UPDATE task SET state='done',resolved_at=?,updated_at=? WHERE job_id=? AND kind='networking' AND state='open'",(now(),now(),job['id']))
        return False
    old=store.one('SELECT * FROM networking_job WHERE job_id=?',(job['id'],))
    # Only an explicit release for this referral policy can permit applying.
    if old and old['state']=='released' and store.get('referral_release:'+job['id'])==label:return eligible(job)
    stamp=now()
    with store.connect(True) as c:
        c.execute("INSERT INTO networking_job(job_id,fingerprint,state,reason,updated_at,held_at) VALUES(?,?,'held',?,?,?) ON CONFLICT(job_id) DO UPDATE SET state='held',reason=excluded.reason,fingerprint=excluded.fingerprint,held_at=coalesce(networking_job.held_at,excluded.held_at),released_at=NULL,updated_at=excluded.updated_at",(job['id'],fingerprint(job),label,stamp,stamp))
        c.execute("UPDATE research_run SET state='cancelled',error='Existing referral; contact research is not needed',updated_at=? WHERE job_id=? AND state IN ('queued','waiting')",(stamp,job['id']))
        c.execute("UPDATE run SET state='cancelled',updated_at=? WHERE job_id=? AND kind='network_score' AND state IN ('queued','waiting')",(stamp,job['id']))
    store.task('networking',label,'Held for your existing referral. No contact search is needed. Release this role only when ready.',job['id'],key='networking:'+job['id'],details={'existing_referral':True,'referral_group':'networking_hold'},priority=2)
    store.execute("UPDATE task SET details=? WHERE job_id=? AND kind='networking' AND state='open'",(dump({'existing_referral':True,'referral_group':'networking_hold'}),job['id']))
    return False


def _requires_score(store,job):
    return job['fit'].get('networking_deferred') or store.get('networking_score_policy_v1',False)


def ensure(store,job_id):
    """True only when networking explicitly permits an application."""
    job=store.job(job_id)
    if job and saic_review.belongs(job):return False
    if referral_label(store,job):return ensure_referral(store,job)
    if not store.get('networking_installed',False):return True
    if not eligible(job):return False
    fp=fingerprint(job)
    row=store.one('SELECT * FROM networking_job WHERE job_id=?',(job_id,))
    if row and row['fingerprint']==fp and row['state'] in ('released','no_contact'):return True
    assessment=job['fit'].get('networking')
    if assessment or _requires_score(store,job):
        if not assessment:
            if row and row['reason']!='Assessing networking fit before contact research':
                with store.connect(True) as c:
                    c.execute("UPDATE networking_job SET state='pending',reason='Assessing networking fit before contact research',held_at=NULL,updated_at=? WHERE job_id=?",(now(),job_id))
                    c.execute("UPDATE task SET state='done',resolved_at=?,updated_at=? WHERE job_id=? AND kind='networking' AND state='open'",(now(),now(),job_id))
                    c.execute("UPDATE research_run SET state='cancelled' WHERE job_id=? AND state IN ('queued','waiting')",(job_id,))
            if not store.one("""SELECT 1 FROM run r WHERE r.job_id=? AND r.kind='network_score'
                AND (r.state IN ('queued','running','waiting') OR (r.state='failed' AND EXISTS (
                     SELECT 1 FROM task WHERE dedup_key='run:'||r.id AND state='open'))) LIMIT 1""",(job_id,)):
                store.enqueue('network_score',job_id,priority=-4)
            return False
        if assessment['score']<settings(store).min_job_score or assessment.get('essential_gap'):
            reason=f"Networking score {assessment['score']}/100; continuing without outreach. "+assessment.get('reason','')
            with store.connect(True) as c:
                c.execute("INSERT INTO networking_job(job_id,fingerprint,state,reason,updated_at,released_at) VALUES(?,?,'released',?,?,?) ON CONFLICT(job_id) DO UPDATE SET fingerprint=excluded.fingerprint,state='released',reason=excluded.reason,updated_at=excluded.updated_at,released_at=excluded.released_at",(job_id,fp,reason,now(),now()))
                c.execute("UPDATE research_run SET state='cancelled',updated_at=? WHERE job_id=? AND state IN ('queued','waiting')",(now(),job_id))
                c.execute("UPDATE task SET state='done',resolved_at=?,updated_at=? WHERE job_id=? AND kind='networking' AND state='open'",(now(),now(),job_id))
            store.event('networking_score_release',reason,job_id)
            return True
    if row and row['fingerprint']==fp:
        if row['reason']=='Assessing networking fit before contact research':
            if store.one("SELECT 1 FROM job_person l JOIN person p ON p.id=l.person_id WHERE l.job_id=? AND p.status<>'closed' LIMIT 1",(job_id,)):
                store.execute("UPDATE networking_job SET state='held',held_at=?,updated_at=?,reason='Suitable contacts found' WHERE job_id=?",(now(),now(),job_id))
                store.task('networking','Start a referral conversation','Suitable contacts are in People. Continue the application when ready.',job_id,key='networking:'+job_id,priority=2)
            else:
                store.execute("UPDATE networking_job SET reason='',updated_at=? WHERE job_id=?",(now(),job_id))
                store.execute("INSERT INTO research_run(id,run_key,job_id,state,available_at,created_at,updated_at) VALUES(?,?,?,'queued',?,?,?)",(uid(),'scored:'+job_id+':'+uid(),job_id,now(),now(),now()))
        return row['state'] in ('no_contact','released')
    with store.connect(True) as c:
        c.execute("INSERT INTO networking_job(job_id,fingerprint,state,updated_at) VALUES(?,?,'pending',?) ON CONFLICT(job_id) DO UPDATE SET fingerprint=excluded.fingerprint,state='pending',reason='',updated_at=excluded.updated_at,held_at=NULL,released_at=NULL",(job_id,fp,now()))
        c.execute("INSERT OR IGNORE INTO research_run(id,run_key,job_id,state,available_at,created_at,updated_at) VALUES(?,?,?,'queued',?,?,?)",(uid(),'job:'+job_id+':'+fp,job_id,now(),now(),now()))
    return False

def job_info(store,job_id):
    row=store.one('SELECT * FROM networking_job WHERE job_id=?',(job_id,))
    job=store.job(job_id);contacts=people(store,job_id=job_id);fit=job['fit'];score=fit.get('networking') or {}
    can_view=bool(contacts) and score.get('score',0)>=settings(store).min_job_score and not score.get('essential_gap') and (fit.get('decision')=='match' or fit.get('manual_approved') is True)
    return {'referral_min_score':referral_min_score(store,job),'referral_label':referral_label(store,job),'research':row,'can_research':qualifies_for_hold(store,job),'can_view_contacts':bool(can_view),'people':contacts,'paused':store.get('preferences',{}).get('paused',True),'browser_mode':store.get('research_browser_mode','manual')}

def people(store,group=None,job_id=None,*,person_id=None,compact=False,conversation=False):
    fields='p.id,p.name,p.role,p.company,p.url,p.reason,p.angle,p.status,p.created_at,p.updated_at' if compact else 'p.*'
    if not compact:fields+=",CASE WHEN ce.person_id IS NULL THEN NULL ELSE json_object('state',ce.state,'address',ce.address,'source_url',ce.source_url,'quote',ce.quote,'checked_at',ce.checked_at) END email_contact"
    if conversation and person_id:
        fields+=""",EXISTS(SELECT 1 FROM network_pick k WHERE k.person_id=p.id) proactive,
                    (SELECT json_group_object(context_key,text) FROM outreach_draft d WHERE d.person_id=p.id) saved"""
    join=''
    if compact or conversation:
        from .proactive.conversations import STAGE_SQL,DUE_SQL,LAST_EVENT_JOIN
        fields+=f', {STAGE_SQL} AS stage, {DUE_SQL} AS due_at'
        join=LAST_EVENT_JOIN
    sql='SELECT '+fields+' FROM person p '+join+(' LEFT JOIN contact_email ce ON ce.person_id=p.id' if not compact else '')
    args=[]
    if job_id:sql+=' JOIN job_person l ON l.person_id=p.id WHERE l.job_id=?';args=[job_id]
    elif group=='jobs':
        active=f"EXISTS(SELECT 1 FROM job_person l JOIN networking_job n ON n.job_id=l.job_id JOIN job j ON j.id=l.job_id WHERE l.person_id=p.id AND NOT {saic_review.SQL} AND j.archived=0 AND j.status NOT IN ('skipped','rejected','withdrawn') AND (n.state='held' OR n.held_at IS NOT NULL OR n.released_at IS NOT NULL OR j.submission_state<>'none') AND (json_extract(j.fit,'$.decision')='match' OR json_extract(j.fit,'$.manual_approved')=1) AND coalesce(json_extract(j.fit,'$.networking.score'),0)>=? AND coalesce(json_extract(j.fit,'$.networking.essential_gap'),0)=0)"
        sql+=" WHERE p.status<>'closed' AND "+active
        args.append(settings(store).min_job_score)
    elif group=='history':
        sql+=" WHERE p.status='closed' AND EXISTS(SELECT 1 FROM job_person l WHERE l.person_id=p.id)"
    if not job_id and group not in ('jobs','history'):
        sql+=' WHERE EXISTS(SELECT 1 FROM job_person l WHERE l.person_id=p.id)'
    if person_id:
        sql+=(' AND ' if ' WHERE ' in sql else ' WHERE ')+'p.id=?';args.append(person_id)
    order='coalesce(l.priority,6),p.updated_at DESC' if job_id else 'p.updated_at DESC'
    rows=store.rows(sql+' ORDER BY '+order,args)
    if not rows:return []
    links={p['id']:[] for p in rows}
    # Fetch associations once, rather than opening a database connection for
    # every person. Full source material is loaded only for a selected contact.
    for link in store.rows('SELECT l.person_id,j.id,j.company,j.title,l.reason,l.referral,l.priority FROM job_person l JOIN job j ON j.id=l.job_id WHERE l.person_id IN ('+','.join('?' for _ in rows)+')',list(links)):
        links[link.pop('person_id')].append(link)
    for p in rows:
        p.pop('general',None);p.pop('general_priority',None)
        if not compact:
            p['sources']=json.loads(p['sources'])
            p['email_contact']=json.loads(p['email_contact']) if p['email_contact'] else None
        p['jobs']=links[p['id']]
        p['priority']=next((j['priority'] for j in p['jobs'] if j['id']==job_id),None) if job_id else None
    if group=='jobs':rows.sort(key=lambda p:min((j['priority'] or 6 for j in p['jobs']),default=6))
    return rows

def profile_url(raw):
    url=canonical_url(str(raw))
    if not url:raise ValueError('A public profile or biography link is required')
    p=urlsplit(url)
    if p.hostname.endswith('linkedin.com'):
        if p.hostname not in ('linkedin.com','www.linkedin.com') or not p.path.startswith('/in/'):raise ValueError('Use the LinkedIn profile link')
        url='https://www.linkedin.com'+p.path.rstrip('/')
    return url

def add_person(store,data,job_id=None):
    if not job_id or not store.job(job_id):raise ValueError('Choose an existing job')
    url=profile_url(data.get('url',''))
    name=str(data.get('name','')).strip()[:200]
    if not name:raise ValueError('Enter a name')
    sources=data.get('sources',[])
    if not isinstance(sources,list):raise ValueError('Invalid sources')
    from .proactive.identity import linked, profile
    with store.connect(True) as c:
        pid=linked(c,profile(url))
        address=(data.get('email_contact') or {}).get('address','')
        if not pid and address:
            matches=c.execute("""SELECT p.id FROM contact_email ce JOIN person p ON p.id=ce.person_id
                                 WHERE ce.state='found' AND lower(ce.address)=lower(?) AND lower(p.name)=lower(?)
                                 LIMIT 2""",(address,name)).fetchall()
            if len(matches)==1:
                pid=matches[0][0]
                c.execute('INSERT OR IGNORE INTO network_profile VALUES(?,?)',(profile(url),pid))
        old=c.execute('SELECT id,sources FROM person WHERE id=?',(pid,)).fetchone() if pid else None
        if not old:pid=uid()
        if old:
            previous=json.loads(old['sources'])
            def same_evidence(left,right):
                return all(left.get(k)==right.get(k) for k in ('url','context','quote','school_evidence','hiring_manager_evidence'))
            fresh=[source for source in sources[:15] if isinstance(source,dict)
                   and not any(same_evidence(source,prior) for prior in previous if isinstance(prior,dict))]
            c.execute('UPDATE person SET sources=?,updated_at=? WHERE id=?',(dump(fresh+previous),now(),pid))
        else:c.execute('INSERT INTO person(id,name,role,company,url,reason,angle,sources,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)',(pid,name,str(data.get('role',''))[:300],str(data.get('company',''))[:200],url,str(data.get('reason',''))[:1500],str(data.get('angle',''))[:1500],dump(sources[:15]),now(),now()))
        if job_id:c.execute('INSERT OR IGNORE INTO job_person(job_id,person_id,reason) VALUES(?,?,?)',(job_id,pid,str(data.get('reason',''))[:1500]))
    return pid,not bool(old)

def _contact_decision(c,job_id,expected_state):
    from . import sessions
    from .workflow import GROUP_SQL
    row=c.execute(f"""SELECT n.state,{GROUP_SQL} stage FROM job j
                     JOIN networking_job n ON n.job_id=j.id WHERE j.id=?""",(job_id,)).fetchone()
    if expected_state is not None and (not row or row['state']!=expected_state):
        raise ValueError('Contact research changed. Refresh before continuing.')
    if not row or not sessions.enabled(c):
        return None
    if row['stage']!='finding_contacts':
        if row['state'] in ('pending','searching','blocked') or row['stage']=='needs_input':
            raise ValueError('The application changed. Refresh it before continuing.')
        return None
    result=sessions.resume_approved(c,job_id)
    if result in ('below_minimum','ineligible'):
        raise ValueError('This application is no longer eligible to continue. Review it before retrying.')
    return result


def release(store,job_id,*,expected_state=None):
    job=store.job(job_id)
    if saic_review.belongs(job):raise ValueError('SAIC uses manual applications only.')
    if referral_label(store,job) and not referral_score_ready(store,job):raise ValueError('This role must meet the referral fit-score threshold before release')
    if not eligible(job) and not (referral_label(store,job) and job['submission_state']=='none' and not job['archived'] and job['status'] in ('saved','discovered','review')):raise ValueError('This job is not eligible to continue')
    ensure(store,job_id)
    label=referral_label(store,job)
    with store.connect(True) as c:
        outcome=_contact_decision(c,job_id,expected_state)
        if label:c.execute("INSERT OR REPLACE INTO setting VALUES(?,?)",('referral_release:'+job_id,dump(label)))
        stamp=now()
        c.execute("UPDATE networking_job SET state='released',released_at=?,updated_at=?,reason='You chose to continue the application' WHERE job_id=?",(stamp,stamp,job_id))
        c.execute("UPDATE research_run SET state='cancelled' WHERE job_id=? AND state IN ('queued','waiting')",(job_id,))
        c.execute("UPDATE task SET state='done',resolved_at=? WHERE job_id=? AND kind='networking' AND state='open'",(stamp,job_id))
    store.event('networking_release','You released the networking hold',job_id)
    if eligible(job) and not outcome:store.enqueue('apply',job_id)
    return outcome


def retry(store,job_id,*,expected_state=None):
    job=store.job(job_id)
    if not eligible(job):raise ValueError('This job is not eligible for research')
    if not qualifies_for_hold(store,job):raise ValueError('Contact research requires a completed qualifying networking score')
    ensure(store,job_id)
    with store.connect(True) as c:
        if c.execute("SELECT id FROM research_run WHERE job_id=? AND state='running'",(job_id,)).fetchone():raise ValueError('Research is already running')
        outcome=_contact_decision(c,job_id,expected_state)
        if not outcome:
            from . import sessions
            if sessions.enabled(c) and not sessions.member(c,job_id):
                raise ValueError('Additional contact searches require an active application.')
        stamp=now()
        c.execute("UPDATE networking_job SET state='pending',reason='',updated_at=? WHERE job_id=? AND state<>'held'",(stamp,job_id))
        if not c.execute("SELECT 1 FROM research_run WHERE job_id=? AND state='queued' AND attempts=0",(job_id,)).fetchone():
            c.execute("UPDATE research_run SET state='cancelled',error='Replaced by your new search' WHERE job_id=? AND state IN ('queued','waiting')",(job_id,))
            c.execute("INSERT INTO research_run(id,run_key,job_id,state,available_at,created_at,updated_at) VALUES(?,?,?,'queued',?,?,?)",(uid(),'retry:'+job_id+':'+uid(),job_id,stamp,stamp,stamp))
    return outcome

def qualifies_for_hold(store,job):
    if referral_label(store,job):return False
    if not eligible(job):return False
    assessment=job['fit'].get('networking')
    if not assessment:return not _requires_score(store,job)
    return assessment.get('score',0)>=settings(store).min_job_score and not assessment.get('essential_gap')

def hold_for_contact(store,job_id):
    if not eligible(store.job(job_id)):return
    ensure(store,job_id)
    if not qualifies_for_hold(store,store.job(job_id)):return
    row=store.one('SELECT state FROM networking_job WHERE job_id=?',(job_id,))
    if not row or row['state']=='released':return
    store.execute("UPDATE networking_job SET state='held',held_at=coalesce(held_at,?),updated_at=?,reason='You linked a job contact' WHERE job_id=?",(now(),now(),job_id))
    store.execute("UPDATE research_run SET state='cancelled' WHERE job_id=? AND state IN ('queued','waiting')",(job_id,))
    store.task('networking','Start a referral conversation','Contact this person yourself, record your progress in People, then choose Continue application when ready.',job_id,key='networking:'+job_id,priority=2)

def complete(store,run,contacts):
    job=store.job(run['job_id']) if run['job_id'] else None
    if not job:return 0
    if not qualifies_for_hold(store,job):
        ensure(store,job['id'])
        return 0
    row=store.one('SELECT * FROM networking_job WHERE job_id=?',(run['job_id'],)) if job else None
    if job and (not eligible(job) or not row or row['state']=='released' or (run.get('fingerprint') and row['fingerprint']!=run['fingerprint'])):return 0
    count=0
    for contact in contacts:
        pid,new=add_person(store,contact,job_id=run['job_id']);count+=int(new)
        if contact.get('email_contact'):
            from .contact_email import save
            save(store,pid,contact['email_contact'])
        elif 'email_contact' in contact and not store.get('preferences',{}).get('paused',True):
            payload={'person_id':pid,'public_checked':not contact.get('public_search_failed')}
            store.enqueue('contact_email',job['id'],payload,priority=25)
        priority=contact.get('priority')
        if type(priority) is int and 1<=priority<=5:
            if job:store.execute('UPDATE job_person SET priority=?,reason=? WHERE job_id=? AND person_id=?',(priority,contact.get('reason','')[:1500],job['id'],pid))
    if job:
        if row['state']=='held' and not contacts:return count
        held=bool(contacts) or bool(store.one("SELECT 1 FROM job_person l JOIN person p ON p.id=l.person_id WHERE l.job_id=? AND p.status<>'closed' LIMIT 1",(job['id'],)))
        store.execute('UPDATE networking_job SET state=?,held_at=?,reason=?,updated_at=? WHERE job_id=?',('held' if held else 'no_contact',now() if held else None,'Suitable contacts found' if held else 'Search completed; no suitable contact found',now(),job['id']))
        if held:
            store.task('networking','Start a referral conversation','Suitable contacts are in People. Contact them yourself, record your progress, then choose Continue application when ready.',job['id'],key='networking:'+job['id'],priority=2)
        else:store.enqueue('apply',job['id'])
    return count

def snapshot(store):
    s=settings(store)
    return {'job_counts':store.rows("SELECT n.state,count(*) count FROM networking_job n JOIN job j ON j.id=n.job_id WHERE j.archived=0 AND j.submission_state='none' AND j.status IN ('matched','queued','applying','needs_you') GROUP BY n.state"),'listings':store.rows("SELECT * FROM research_listing WHERE state='needs_external_link' ORDER BY checked_at DESC LIMIT 30"),'settings':s.model_dump(),'connections':store.rows('SELECT * FROM research_connection ORDER BY site'),'runs':store.rows("SELECT r.*,j.company,j.title FROM research_run r LEFT JOIN job j ON j.id=r.job_id WHERE r.job_id IS NOT NULL OR r.run_key LIKE 'jobs:%' ORDER BY r.created_at DESC LIMIT 15"),'browser_mode':store.get('research_browser_mode','manual'),'error':store.get('research_error')}

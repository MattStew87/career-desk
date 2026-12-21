"""One explicit search and one frozen shortlist per batch."""
import json
import re
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from ..store import now, uid, dump, preserve_posting
from .. import compensation, roles
from ..saic_review import SQL as SAIC,protected
from . import shortlist

TZ = ZoneInfo("America/New_York")
SIZE = 40
OPEN = "SELECT * FROM daily_batch WHERE state!='finished'"
MEMBERS = f"SELECT i.job_id FROM batch_item i JOIN daily_batch b ON b.id=i.batch_id JOIN job j ON j.id=i.job_id WHERE b.state='applying' AND i.approved=1 AND NOT {SAIC}"
POOL = f"SELECT i.job_id FROM batch_item i JOIN daily_batch b ON b.id=i.batch_id JOIN job j ON j.id=i.job_id WHERE b.state='searching' AND i.approved=0 AND NOT {SAIC}"


def enabled(c):
    return bool(c.execute("SELECT 1 FROM setting WHERE key='daily_sessions'").fetchone())


def member(c, jid):
    return bool(c.execute(f"SELECT 1 WHERE ? IN ({MEMBERS})",(jid,)).fetchone())


def authorize(c, jid):
    if protected(c,jid):raise ValueError('SAIC uses manual applications only.')
    if enabled(c):
        prefs=c.execute("SELECT value FROM setting WHERE key='preferences'").fetchone()
        if not member(c,jid) or not prefs or json.loads(prefs[0]).get('paused',True):
            raise ValueError('Only an approved job in the running batch can be submitted')


def import_capacity(c, batch):
    """Keep a bounded reserve of ungraded candidates while early results arrive."""
    import math
    waiting = c.execute("""SELECT count(*) FROM batch_item i JOIN run r ON i.job_id=r.job_id
        WHERE i.batch_id=? AND i.approved=0 AND r.kind='evaluate'
        AND r.state IN ('staged','queued','running')""", (batch['id'],)).fetchone()[0]
    floor = c.execute("SELECT json_extract(value,'$.min_score') FROM setting WHERE key='preferences'").fetchone()[0]
    graded, good = c.execute("""SELECT count(*),count(*) FILTER (WHERE j.status IN ('review','matched')
        AND json_extract(j.fit,'$.score')>=?) FROM batch_item i JOIN job j ON i.job_id=j.id
        WHERE i.batch_id=? AND i.approved=0 AND json_extract(j.fit,'$.score') IS NOT NULL""",
        (floor if floor is not None else 75, batch['id'])).fetchone()
    if good >= SIZE:
        from .engine import _ranked
        profile = c.execute("SELECT value FROM setting WHERE key='profile'").fetchone()
        good = len(_ranked(c, now(), floor if floor is not None else 75, json.loads(profile[0]) if profile else {}))
        if good >= SIZE:
            return False
    # Smoothed 40% initial yield. This limits read-ahead only, never the number graded.
    demand = math.ceil(max(0, SIZE-good) * (graded+5)/(good+2))
    return waiting < min(SIZE*4, max(1, demand))


def claim_filter(c, kinds=None):
    if not enabled(c):
        return ''
    batch=c.execute(OPEN).fetchone()
    scope="r.kind IN ('mail','answer')"
    prefs=c.execute("SELECT value FROM setting WHERE key='preferences'").fetchone()
    if batch and prefs and not json.loads(prefs[0]).get('paused',True):
        if batch['state']=='searching':
            if (not kinds or 'import' in kinds) and import_capacity(c, batch):
                cutoff = float(batch['started'])
                scope+=f" OR (r.kind='import' AND r.created_at<={cutoff} AND r.available_at<={cutoff})"
            scope+=f""" OR r.kind IN ('scan','company_board','posting_check','reader_repair')
                        OR (r.kind='evaluate' AND r.job_id IN ({POOL}))"""
        elif batch['state']=='applying':
            scope+=f""" OR r.kind='contact_email'
                        OR (r.kind IN ('apply','network_score','posting_check','evaluate') AND r.job_id IN ({MEMBERS}))"""
    return ' AND ('+scope+')'


def identities(job):
    from ..company_policy import role_keys
    from ..job_links import specific_form
    application = job.get('apply_url')
    keys=role_keys({'url':job.get('url'),'apply_url':application if specific_form(application) else None})
    if job.get('external_key'):
        keys.add(job['external_key'])
    return keys


def rank(row, stamp):
    try:
        date=datetime.fromisoformat(row['posted_at'].replace('Z','+00:00'))
        published=(date if date.tzinfo else date.replace(tzinfo=timezone.utc)).timestamp()
        if not 0 < published <= stamp:
            raise ValueError
        source='Posted'
    except (ValueError,TypeError,AttributeError,OverflowError):
        published=row['created_at']
        source='First seen'
    weight=5 if source=='Posted' else 1
    bonus=round(weight*max(0,1-max(0,stamp-published)/(14*86400)),3)
    return bonus,source,published


def screening_priority(job):
    """Lower first. Order the pool once using the same clock for every board."""
    from ..location_policy import priority
    title=job['title']
    text=job['description'] or ''
    ai=roles.AI_TITLE.search(title)
    data=roles.DATA_TITLE.search(title)
    duties=bool(roles.WORKFLOW.search(text) or roles.DATA_WORK.search(text))
    fit=12 if ai else 10 if data else 8 if duties else 0
    bonus=rank(job,job['started'])[0]
    early=bool(re.search(r'\b(?:junior|jr|entry|new grad|associate|engineer I)\b',title,re.I))
    return round(100*(priority(job)/20-fit-3*duties-2*early-bonus))


def collect(c, values, key, found, fields):
    """Re-observe overflow candidates, but never re-enter a previous pick."""
    from ..job_links import unrelated_ats_alias
    batch=c.execute(OPEN).fetchone()
    if not batch or batch['state']!='searching':
        raise ValueError('Start a search before importing a posting')
    keys=identities(values)|{key}
    prior=c.execute("SELECT j.*,p.identity claimed_key FROM posting_identity p JOIN job j ON p.job_id=j.id WHERE p.identity IN ("+
                    ','.join('?' for _ in keys)+") ORDER BY j.archived LIMIT 1",tuple(keys)).fetchone()
    existing=prior or found
    if prior and unrelated_ats_alias(prior, prior['claimed_key']) and not unrelated_ats_alias(fields, prior['claimed_key']):
        protected = c.execute("""SELECT 1 FROM company_slot WHERE job_id=? UNION ALL
            SELECT 1 FROM event WHERE job_id=? AND kind IN ('submitting','submission_observation','submitted','email_receipt')""",
                              (prior['id'], prior['id'])).fetchone()
        if not protected:
            existing = found if found and found['id'] != prior['id'] else None
            if prior['external_key'] == key and not existing:
                fields['external_key'] = fields['url']
    if not existing:
        from .. import reposts
        existing = reposts.find(c, fields)
        if existing:
            # Cache a repeated detail read for this search, never a permanent exact identity.
            c.executemany('INSERT OR REPLACE INTO posting_identity VALUES(?,?)',
                          (('copy:' + batch['id'] + ':' + identity, existing['id']) for identity in keys))
    if existing:
        jid=existing['id']
        retired=c.execute('SELECT * FROM retired_job WHERE job_id=?',(jid,)).fetchone()
        if retired and retired['replacement']:
            jid=retired['replacement']
            retired=None
        old=c.execute('SELECT * FROM job WHERE id=?',(jid,)).fetchone()
        if old['submission_state']!='none' or old['applied_at'] or not old['archived']:
            return jid,False
        fields['created_at']=old['created_at']
        if retired:
            if c.execute("SELECT 1 FROM event WHERE job_id=? AND kind IN ('submitting','submission_observation','submitted','email_receipt')",(jid,)).fetchone():
                return jid,False
            # Keep the canonical ATS key on the live job for receipt reconciliation.
            c.execute("UPDATE job SET external_key=? WHERE id=?",('retired:'+jid,jid))
        else:
            seen=c.execute("""SELECT count(*),max(position),max(batch_id=?) FROM batch_item
                              WHERE job_id=?""",(batch['id'],jid)).fetchone()
            if not seen[0] or seen[1] or seen[2] or old['status']=='skipped':
                return jid,False
            fields.update(id=jid,external_key=old['external_key'])
            fields['requirements']=preserve_posting(fields['requirements'],old['requirements'])
            if not fields.get('posted_at'):
                fields['posted_at']=old['posted_at']
    fields.update(archived=1,status='discovered',submission_state='none',applied_at=None)
    cols=','.join(fields)
    updates=','.join(f'{x}=excluded.{x}' for x in fields if x not in ('id','external_key','created_at'))
    c.execute(f"INSERT INTO job ({cols}) VALUES ({','.join('?' for _ in fields)}) ON CONFLICT(id) DO UPDATE SET {updates}",tuple(fields.values()))
    if existing and retired:
        c.execute('UPDATE retired_job SET replacement=? WHERE job_id=?',(fields['id'],jid))
    for identity in keys:
        c.execute("INSERT OR REPLACE INTO posting_identity VALUES(?,?)",(identity,fields['id']))
    c.execute("INSERT INTO batch_item(batch_id,job_id) VALUES(?,?)",(batch['id'],fields['id']))
    return fields['id'],True


def _pause(c, value):
    c.execute("UPDATE setting SET value=json_set(value,'$.paused',json(?)) WHERE key='preferences'",(dump(value),))


def _finish(c, batch, reason):
    c.execute("UPDATE daily_batch SET state='finished',ended=?,reason=? WHERE id=?",(now(),reason,batch['id']))
    _pause(c,True)


def _open_batch(c,state):
    stamp=now()
    bid=uid()
    c.execute("INSERT INTO daily_batch(id,day,state,started,profile_version) VALUES(?,?,?,?,?)",
              (bid,datetime.fromtimestamp(stamp,TZ).date().isoformat(),state,stamp,roles.VERSION))
    _pause(c,False)
    return bid


def resume_approved(c,jid):
    """Join one approved pick to the current run, or start a scoped continuation."""
    job=c.execute(f"""SELECT j.salary_min,j.salary_max,j.currency,j.salary_period FROM job j
        WHERE j.id=? AND j.status IN ('matched','queued') AND j.archived=0 AND j.submission_state='none'
        AND j.applied_at IS NULL AND NOT {SAIC}
        AND EXISTS (SELECT 1 FROM batch_item WHERE job_id=j.id AND approved=1)
        AND NOT EXISTS (SELECT 1 FROM networking_job WHERE job_id=j.id AND state='held')
        AND NOT EXISTS (SELECT 1 FROM posting_check WHERE job_id=j.id AND state IN ('pending','unknown','closed'))
        AND NOT EXISTS (SELECT 1 FROM setting WHERE key='application_drain' AND json_extract(value,'$.enabled'))""",
        (jid,)).fetchone()
    if not job:return 'ineligible'
    profile=c.execute("SELECT value FROM setting WHERE key='profile'").fetchone()
    if compensation.band(dict(job),json.loads(profile[0]) if profile else {})=='below_minimum':
        return 'below_minimum'
    batch=c.execute(OPEN).fetchone()
    bid=batch['id'] if batch else _open_batch(c,'applying')
    c.execute("""INSERT INTO batch_item(batch_id,job_id,approved) VALUES(?,?,1)
                 ON CONFLICT(batch_id,job_id) DO NOTHING""",(bid,jid))
    if batch and batch['state']!='applying':
        return 'waiting'
    if c.execute("SELECT 1 FROM setting WHERE key='preferences' AND json_extract(value,'$.paused')").fetchone():
        return 'paused'
    return 'queued'


def resume_answer(c,jid):
    return {
        'ineligible':'Answer saved. Application batch unchanged.',
        'below_minimum':'Answer saved. Pay is below your current minimum.',
        'waiting':'Answer saved. This role will continue when the current session starts applying.',
        'paused':'Answer saved. The application will continue when you resume the batch.',
        'queued':'Answer saved. Application queued to continue.',
    }[resume_approved(c,jid)]


def _selection(body):
    jobs=body.get('jobs')
    if (not isinstance(jobs,list) or not 1<=len(jobs)<=SIZE or
            not all(isinstance(jid,str) and jid for jid in jobs) or len(set(jobs))!=len(jobs)):
        raise ValueError('Select up to 40 distinct jobs')
    return jobs


def review_rows(db, ids):
    """Use the same eligibility checks when showing and accepting a selection."""
    from ..workflow import GROUP_SQL
    if not ids:
        return {}
    rows=db.execute(f"""SELECT j.id,j.updated_at,j.salary_min,j.salary_max,j.currency,j.salary_period FROM job j WHERE j.id IN ({','.join('?' for _ in ids)})
        AND j.status='review' AND j.submission_state='none' AND j.archived=0
        AND EXISTS (SELECT 1 FROM batch_item i WHERE i.job_id=j.id AND i.approved=1)
        AND ({GROUP_SQL})='review'
        AND NOT EXISTS (SELECT 1 FROM posting_check p WHERE p.job_id=j.id AND p.state='closed')
        AND NOT EXISTS (SELECT 1 FROM networking_job n WHERE n.job_id=j.id AND n.state='held')
        AND NOT EXISTS (SELECT 1 FROM run r WHERE r.job_id=j.id AND r.kind='apply'
                        AND r.state IN ('queued','running'))""",ids)
    persisted=db.execute("SELECT value FROM setting WHERE key='profile'").fetchone()
    profile=json.loads(persisted[0]) if persisted else {}
    return {job['id']:job for job in map(dict,rows) if compensation.band(job,profile)!='below_minimum'}


def _approve_review(c, body, bid, stamp):
    if 'job_id' in body and 'jobs' in body:
        raise ValueError('Specify one selection of jobs')
    ids=_selection(body if 'jobs' in body else {'jobs':[body.get('job_id')]})
    jobs=review_rows(c,ids)
    seen=body.get('reviewed')
    if len(jobs)!=len(ids) or seen is not None and seen!={jid:j['updated_at'] for jid,j in jobs.items()}:
        raise ValueError('A selected role changed. Refresh and review your selection again.')
    for jid in ids:
        c.execute("""UPDATE job SET status='matched',updated_at=?,
                     fit=json_set(fit,'$.manual_approved',json('true'),'$.approved_at',?)
                     WHERE id=?""",(stamp,stamp,jid))
        c.execute("UPDATE task SET state='done',resolved_at=?,updated_at=? WHERE job_id=? AND state='open' AND kind='review'",(stamp,stamp,jid))
        c.execute("""INSERT INTO batch_item(batch_id,job_id,approved) VALUES(?,?,1)
                     ON CONFLICT(batch_id,job_id) DO UPDATE SET approved=1""",(bid,jid))


def action(store, name, body):
    with store.connect(True) as c:
        if not enabled(c):
            raise ValueError('Daily sessions are not configured')
        batch=c.execute(OPEN).fetchone()
        last=c.execute(shortlist.LATEST).fetchone()
        if (last['id'] if last else None)!=body.get('id'):
            raise ValueError('The batch changed. Refresh before continuing.')
        if name in ('start','continue','approve_review'):
            if batch and (name=='start' or batch['state']!='applying'):
                raise ValueError('Finish or resume the current batch first')
            if batch and store.get('preferences',{}).get('paused',True):
                raise ValueError('Resume the paused batch on Today first')
            if store.get('application_drain',{}).get('enabled'):
                raise ValueError('Finish the previous application batch first')
            if name=='start':
                _,picks=shortlist.current(c)
                if any(pick['blocks_next'] for pick in picks):
                    raise ValueError('Resolve or skip the remaining roles on Today before starting another search.')
            state='searching' if name=='start' else 'applying'
            bid=batch['id'] if batch else _open_batch(c,state)
            stamp=now()
            if state=='searching':
                c.execute("""INSERT INTO run(id,kind,payload,state,available_at,created_at,updated_at)
                          VALUES(?,'scan',?,'queued',?,?,?)""",(uid(),dump({'batch':bid}),stamp,stamp,stamp))
                if store.get('networking_installed') and store.get('research_browser_mode')=='research':
                    c.execute("""INSERT INTO research_run(id,run_key,state,available_at,created_at,updated_at)
                               VALUES(?,?,'queued',?,?,?)""",(uid(),'jobs:'+bid,stamp,stamp,stamp))
            elif name=='approve_review':
                _approve_review(c,body,bid,stamp)
            else:
                jid=body.get('job_id')
                if protected(c,jid):raise ValueError('SAIC uses manual applications only.')
                previous=c.execute("""SELECT j.status FROM batch_item i JOIN job j ON i.job_id=j.id
                    WHERE i.approved=1 AND j.id=? AND j.archived=0 AND j.submission_state='none'""",(jid,)).fetchone()
                if not previous or previous['status'] not in ('matched','queued'):
                    raise ValueError('Only previously approved, ready jobs can resume')
                if c.execute("SELECT 1 FROM networking_job WHERE job_id=? AND state='held'",(jid,)).fetchone():
                    raise ValueError('Release the networking or referral hold before resuming this application')
                if c.execute("SELECT 1 FROM networking_job WHERE job_id=? AND state IN ('blocked','pending','searching')",(jid,)).fetchone():
                    raise ValueError('Retry contact research or choose Apply without networking first.')
                if c.execute("SELECT 1 FROM batch_item WHERE batch_id=? AND job_id=?",(bid,jid)).fetchone():
                    raise ValueError('This application is already in the current batch')
                c.execute("INSERT INTO batch_item(batch_id,job_id,approved) VALUES(?,?,1)",(bid,jid))
        elif not batch:
            raise ValueError('No open batch')
        elif name=='finish':
            if (batch['state']=='review') != (body.get('skip_all') is True):
                raise ValueError('The review changed. Refresh before ending this batch.')
            if c.execute("SELECT 1 FROM run WHERE state='running' AND kind NOT IN ('mail','answer')").fetchone() or c.execute("SELECT 1 FROM research_run WHERE state='running'").fetchone():
                raise ValueError('Pause first and wait for current work to finish')
            c.execute("UPDATE run SET state='cancelled' WHERE state IN ('queued','staged') AND kind NOT IN ('mail','answer','import')")
            c.execute("UPDATE research_run SET state='cancelled' WHERE state='queued' AND job_id IS NULL")
            if batch['state']=='review':
                shortlist.skip_unselected(c,batch['id'])
            _finish(c,batch,'Ended by you')
        elif name in ('pause','resume') and batch['state'] in ('searching','applying'):
            _pause(c,name=='pause')
            if name=='resume':
                c.execute("UPDATE daily_batch SET reason='' WHERE id=?",(batch['id'],))
                c.execute("UPDATE run SET available_at=? WHERE state='queued' AND error IS NULL AND job_id IN (SELECT job_id FROM batch_item WHERE batch_id=?)",(now(),batch['id']))
        elif name=='approve' and batch['state']=='review':
            ids=_selection(body)
            floor=store.get('preferences',{}).get('min_score',75)
            profile=store.get('profile',{})
            selected=c.execute(f"""SELECT j.id,j.status,j.fit,j.salary_min,j.salary_max,j.currency,j.salary_period
                FROM batch_item i JOIN job j ON j.id=i.job_id
                WHERE i.batch_id=? AND j.id IN ({','.join('?' for _ in ids)})
                AND i.position IS NOT NULL AND j.archived=1 AND NOT {SAIC}
                AND j.status IN ('review','matched') AND j.submission_state='none'""",(batch['id'],*ids)).fetchall()
            if len(selected)!=len(ids):
                raise ValueError('A selected role is no longer available')
            for job in selected:
                jid=job['id']
                band=compensation.band(dict(job),profile)
                if band=='below_minimum':
                    raise ValueError(compensation.EXCLUDED)
                fit=json.loads(job['fit'])
                if fit['score']<floor:
                    raise ValueError('A selected role is below your current threshold')
                c.execute("UPDATE batch_item SET approved=1 WHERE batch_id=? AND job_id=?",(batch['id'],jid))
                status='review' if band=='selective' else job['status']
                c.execute('UPDATE job SET archived=0,status=? WHERE id=?',(status,jid))
                if status=='review':
                    c.execute("""INSERT INTO task(id,kind,title,body,job_id,state,priority,details,created_at,updated_at,dedup_key)
                        VALUES(?,'review','Review this match',?,?,'open',3,?,?,?,?)""",
                        (uid(),fit['summary'],jid,dump({'concerns':fit['concerns']}),now(),now(),'review:'+jid))
            shortlist.skip_unselected(c,batch['id'])
            c.execute("UPDATE daily_batch SET state='applying' WHERE id=?",(batch['id'],))
            _pause(c,False)
        else:
            raise ValueError('This action is unavailable for this batch')
    store.event('batch','Daily session · '+name)
    return {'ok':True}


def report(store,jid,body,*,stage='agent_issue'):
    """Record an external submission without clicking or retrying anything."""
    from . import screenshots
    evidence=str(body.get('evidence') or '').strip()
    if body.get('outcome') not in ('received','pending'):
        raise ValueError('Choose the outcome of the manual application')
    received=body['outcome']=='received'
    screenshot=body.get('screenshot')
    proof={'manual':True,'receipt':evidence}
    with store.connect(True) as c:
        screenshots.check_stage(c,jid,stage)
        if screenshot:
            if not received or stage!='agent_issue':
                raise ValueError('Only an Agent Issue can be confirmed with a screenshot.')
            screenshots.check_current(c,jid,screenshot)
            if not (store.root/screenshot).is_file():
                raise ValueError('The screenshot is no longer available. Upload a new one.')
            proof.update(screenshot=screenshot,receipt='Employer receipt confirmed by user from screenshot')
        elif received and len(evidence)<10:
            raise ValueError('Include the success message, receipt or portal confirmation')
        stamp=now()
        if stage=='saic_review':
            c.execute("""UPDATE task SET state='done',updated_at=?,resolved_at=? WHERE job_id=?
                AND kind IN ('networking','review','resume_review') AND state='open'""",(stamp,stamp,jid))
        c.execute("UPDATE run SET state='cancelled',updated_at=? WHERE state='queued' AND job_id=?",(stamp,jid))
        c.execute("UPDATE task SET state='done',updated_at=?,resolved_at=? WHERE job_id=? AND kind IN ('browser','worker') AND state='open'",(stamp,stamp,jid))
        c.execute("UPDATE job SET status=?,submission_state=?,applied_at=?,updated_at=? WHERE id=?",
                  ('applied' if received else 'uncertain','confirmed_manual' if received else 'pending',stamp,stamp,jid))
        for event in ('submitting','reconciled' if received else 'submission_observation'):
            c.execute('INSERT INTO event VALUES(?,?,?,?,?,?)',
                      (uid(),jid,event,'Manual application confirmed' if received else 'Manual application awaiting receipt',
                       dump(proof),stamp))
    if not received:
        store.task('submission_uncertain','Waiting for a receipt','Manual submission reported. Check email or the employer portal before retrying.',jid,priority=1)
        store.watch_submission_inbox()
    return {'ok':True}

"""Freeze rankings once, then dispatch only eligible approved jobs."""
import json
import re
from datetime import datetime

from .. import compensation, networking, roles
from ..location_policy import priority
from ..profile import readiness
from ..store import now
from ..workflow import capacity
from . import shortlist
from . import OPEN, MEMBERS, POOL, SIZE, TZ, _finish, _pause, rank


def level(row):
    title=row['title']+' '+json.loads(row['fit']).get('seniority','')
    if re.search(r'\b(junior|jr|entry|new grad|associate|engineer I)\b',title,re.I):
        return 0
    return 2 if re.search(r'\b(mid|II|intermediate)\b',title,re.I) else 1


def _ranked(c, stamp, floor, profile):
    rows=c.execute(f"""SELECT j.* FROM job j WHERE id IN ({POOL}) AND archived=1
        AND status IN ('matched','review') AND submission_state='none'
        AND json_extract(fit,'$.score')>=?""",(floor,))
    eligible=[]
    for row in rows:
        job=dict(row)
        if compensation.band(job,profile)=='below_minimum':continue
        fit=json.loads(job['fit'])
        bonus,source,_=rank(job,stamp)
        ordering=(-(fit['score']+bonus),(fit.get('role_track') or roles.family(job))!='ai',
                  level(job),priority(job),job['id'])
        eligible.append((ordering,bonus,source,job['id']))
    return eligible


def freeze(store,batch,*,limited=False):
    """Release only vacant slots. Freeze approval once all claimed producers settle."""
    stamp=now()
    with store.connect(True) as c:
        current=c.execute(OPEN).fetchone()
        if not current or current['id']!=batch['id'] or current['state']!='searching':
            return
        prefs=json.loads(c.execute("SELECT value FROM setting WHERE key='preferences'").fetchone()[0])
        if prefs.get('paused',True):
            return
        if c.execute("SELECT 1 FROM run WHERE kind='scan' AND state='queued'").fetchone():
            return
        eligible=_ranked(c, stamp, prefs.get('min_score',75), store.get('profile',{}))
        if limited:
            c.execute(f"""UPDATE run SET state='waiting',error='Grading limit reached'
                WHERE state='queued' AND kind='evaluate' AND job_id IN ({POOL})""")
        active=c.execute(f"""SELECT count(*) FROM run WHERE kind='evaluate'
            AND state IN ('queued','running') AND job_id IN ({POOL})""").fetchone()[0]
        due=c.execute("""SELECT 1 FROM run WHERE kind='import' AND state='queued'
            AND created_at<=? AND available_at<=? LIMIT 1""",(batch['started'],batch['started'])).fetchone()
        running=c.execute("SELECT 1 FROM run WHERE state='running' AND kind IN ('scan','import') LIMIT 1").fetchone()
        if running and c.execute("""SELECT 1 FROM run WHERE state='running' AND kind='import'
                                   AND created_at>? LIMIT 1""", (batch['started'],)).fetchone():
            return  # Drain work that does not belong to this search before releasing grades.
        vacancies=SIZE-len(eligible)-active
        if not limited and vacancies>0:
            released=c.execute(f"""UPDATE run SET state='queued',updated_at=? WHERE id IN (
                SELECT id FROM run WHERE kind='evaluate' AND state='staged' AND job_id IN ({POOL})
                ORDER BY priority,created_at,id LIMIT ?)""",(stamp,vacancies))
            if released.rowcount:
                return
        if active or running or (due and not limited and len(eligible)<SIZE):
            return
        key='jobs:'+batch['id']
        research=c.execute("SELECT state FROM research_run WHERE run_key=? AND state IN ('queued','running')",(key,)).fetchone()
        if research:
            if research['state']=='running' or store.get('research_browser_mode')=='research':
                return
            c.execute("UPDATE research_run SET state='waiting' WHERE run_key=? AND state='queued'",(key,))
        c.execute(f"""UPDATE run SET state='cancelled',updated_at=? WHERE kind='evaluate'
                      AND state='staged' AND job_id IN ({POOL})""",(stamp,))
        reason='Grading limit reached' if limited else ('Shortlist full' if len(eligible)>=SIZE else 'Available sources exhausted')
        c.execute("UPDATE daily_batch SET reason=? WHERE id=?",(reason,batch['id']))
        for position,(_,bonus,source,jid) in enumerate(sorted(eligible)[:SIZE],1):
            c.execute("UPDATE batch_item SET position=?, bonus=?, date_source=? WHERE job_id=? AND batch_id=?",
                      (position,bonus,source,jid,batch['id']))
        if eligible:
            c.execute("UPDATE daily_batch SET state='review' WHERE id=?",(batch['id'],))
            _pause(c,True)
        elif c.execute("SELECT 1 FROM batch_item WHERE batch_id=? AND approved=1",(batch['id'],)).fetchone():
            c.execute("UPDATE daily_batch SET state='applying' WHERE id=?",(batch['id'],))
        else:
            _finish(c,batch,'Grading limit reached' if limited else 'No qualifying roles found')


def tick(store):
    batch=store.one(OPEN)
    if not batch or batch['state']=='review' or store.get('preferences',{}).get('paused',True):
        return
    limits=capacity(store)
    limit_reached=(limits['call_limit'] and limits['calls']>=limits['call_limit'])
    if batch['state']=='searching':
        limited=limit_reached or (limits['evaluation_limit'] and limits['evaluations']>=limits['evaluation_limit'])
        # Recheck batch ownership and all work under the writer lock.
        freeze(store,batch,limited=limited)
        return
    if limit_reached or (limits['submission_limit'] and limits['submissions']>=limits['submission_limit']):
        with store.connect(True) as c:
            _pause(c,True)
            c.execute("UPDATE daily_batch SET reason='Daily limit reached' WHERE id=?",(batch['id'],))
        return
    ready_query=f"""SELECT j.id FROM job j WHERE j.id IN ({MEMBERS}) AND j.status IN ('matched','queued')
        AND j.archived=0 AND j.submission_state='none' AND NOT EXISTS
        (SELECT 1 FROM posting_check p WHERE p.job_id=j.id AND p.state IN ('pending','unknown','closed'))"""
    ready=store.rows(ready_query)
    if ready and not all(item['ok'] for item in readiness(store)):
        with store.connect(True) as c:
            _pause(c,True)
            c.execute("UPDATE daily_batch SET reason='Check setup before continuing' WHERE id=?",(batch['id'],))
        return
    for row in ready:
        if networking.ensure(store,row['id']):
            store.enqueue('apply',row['id'])
    with store.connect(True) as c:
        if c.execute(f"""SELECT 1 FROM run WHERE job_id IN ({MEMBERS}) AND state IN ('running','queued')
                   AND kind IN ('answer','apply','network_score','evaluate','contact_email')""").fetchone():
            return
        if c.execute(f"""SELECT 1 FROM research_run WHERE job_id IN ({MEMBERS}) AND state IN ('running','queued')""").fetchone() and store.get('research_browser_mode')=='research':
            return
        # An approval can join while the worker is dispatching the earlier list.
        dispatched={row['id'] for row in ready}
        if any(row['id'] not in dispatched for row in c.execute(ready_query)):
            return
        if c.execute("SELECT 1 FROM daily_batch WHERE id=? AND state='applying'",(batch['id'],)).fetchone():
            _finish(c,batch,'Batch complete')


def dashboard(store):
    with store.snapshot_connection() as c:
        latest=c.execute(shortlist.LATEST).fetchone()
        available=not store.get('application_drain',{}).get('enabled')
        if not latest:
            return {'state':'idle','id':None,'items':[],'today':False,'blocked':0,'can_start':available}
        request,items=shortlist.current(c)
        batch=dict(latest)
        origin=request or latest
        batch['started']=origin['started']
        batch['day']=origin['day']
        batch['today']=origin['day']==datetime.now(TZ).date().isoformat()
        bid=origin['id']
        window=(origin['started'],origin['ended'] or now())
        batch.update(store.one("""SELECT count(*) searched,count(json_extract(j.fit,'$.score')) graded
            FROM batch_item i JOIN job j ON i.job_id=j.id WHERE batch_id=?
            AND (i.position IS NOT NULL OR i.approved=0)""",(bid,)))
        batch['sources']=store.one("""SELECT count(*) checked,count(last_error) errors FROM source
            WHERE last_checked BETWEEN ? AND ? AND NOT saic_job(name,locator,'','','')""",window)
        scan=c.execute("""SELECT details FROM event WHERE kind='scan' AND created_at>=?
                          AND json_extract(details,'$.batch')=? ORDER BY created_at DESC LIMIT 1""",(window[0],bid)).fetchone()
        stats=json.loads(scan[0]) if scan else {}
        batch['listings']=stats.get('listings')
        batch['partial']=stats.get('partial',0)
        if 'checked' in stats:
            batch['sources']={'checked':stats['checked'],'errors':stats['errors']}
        batch['unresolved']=stats.get('unresolved',0)
        batch['deferred_alerts']=c.execute("""SELECT count(*) FROM run WHERE kind='import'
                AND state='queued' AND created_at<=? AND available_at<=?""",(window[0],window[0])).fetchone()[0]
        batch['failures']=store.one("""SELECT count(*) n FROM run WHERE updated_at>=? AND updated_at<=?
                AND kind IN ('evaluate','scan','import') AND state IN ('failed','waiting')""",window)['n']
        batch['failures']+=store.one("SELECT count(*) n FROM research_run WHERE run_key=? AND state IN ('waiting','failed')",('jobs:'+bid,))['n']
        profile=store.get('profile',{})
    for item in items:
        item['pay_band']=compensation.band(item,profile)
        item['date']=rank(item,batch['started'])[2]
    batch['items']=items
    batch['shortlisted']=len(items)
    batch['selected']=sum(r['approved'] for r in items)
    batch['confirmed']=sum(r['submission_state'] in ('confirmed','confirmed_manual') for r in items)
    batch['attempted']=sum(r['attempted'] for r in items)
    batch['blocked']=sum(r['blocks_next'] for r in items)
    batch['can_start']=available and batch['state']=='finished' and not batch['blocked']
    return batch

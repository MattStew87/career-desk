"""Freeze rankings once, then dispatch only eligible approved jobs."""
import json
import re
from datetime import datetime

from .. import compensation, networking, roles
from ..location_policy import priority
from ..profile import readiness
from ..store import now
from ..workflow import GROUP_SQL, capacity
from . import OPEN, MEMBERS, POOL, SIZE, TZ, _finish, _pause, rank


def level(row):
    title=row['title']+' '+json.loads(row['fit']).get('seniority','')
    if re.search(r'\b(junior|jr|entry|new grad|associate|engineer I)\b',title,re.I):
        return 0
    return 2 if re.search(r'\b(mid|II|intermediate)\b',title,re.I) else 1


def freeze(store,batch):
    stamp=now()
    floor=store.get('preferences',{}).get('min_score',75)
    rows=store.rows(f"""SELECT j.* FROM job j WHERE id IN ({POOL}) AND archived=1
        AND status IN ('matched','review') AND submission_state='none'
        AND json_extract(fit,'$.score')>=?""",(floor,))
    eligible=[]
    profile=store.get('profile',{})
    for job in rows:
        if compensation.band(job,profile)=='below_minimum':continue
        fit=json.loads(job['fit'])
        bonus,source,_=rank(job,stamp)
        ordering=(-(fit['score']+bonus),(fit.get('role_track') or roles.family(job))!='ai',
                  level(job),priority(job),job['id'])
        eligible.append((ordering,bonus,source,job['id']))
    with store.connect(True) as c:
        current=c.execute(OPEN).fetchone()
        if not current or current['id']!=batch['id'] or current['state']!='searching':
            return
        for position,(_,bonus,source,jid) in enumerate(sorted(eligible)[:SIZE],1):
            c.execute("UPDATE batch_item SET position=?, bonus=?, date_source=? WHERE job_id=? AND batch_id=?",
                      (position,bonus,source,jid,batch['id']))
        if eligible:
            c.execute("UPDATE daily_batch SET state='review' WHERE id=?",(batch['id'],))
            _pause(c,True)
        elif c.execute("SELECT 1 FROM batch_item WHERE batch_id=? AND approved=1",(batch['id'],)).fetchone():
            c.execute("UPDATE daily_batch SET state='applying' WHERE id=?",(batch['id'],))
        else:
            _finish(c,batch,'No qualifying roles found')


def tick(store):
    batch=store.one(OPEN)
    if not batch or batch['state']=='review' or store.get('preferences',{}).get('paused',True):
        return
    limits=capacity(store)
    limit_reached=(limits['call_limit'] and limits['calls']>=limits['call_limit'])
    if batch['state']=='searching':
        if limit_reached or (limits['evaluation_limit'] and limits['evaluations']>=limits['evaluation_limit']):
            store.execute(f"UPDATE run SET state='waiting',error='Grading limit reached' WHERE state='queued' AND kind='evaluate' AND job_id IN ({POOL})")
        if store.one(f"""SELECT 1 FROM run WHERE state IN ('queued','running')
               AND (kind IN ('scan','import') OR (kind='evaluate' AND job_id IN ({POOL})))"""):
            return
        if store.one("SELECT 1 FROM research_run WHERE run_key=? AND state IN ('queued','running')",('jobs:'+batch['id'],)):
            if store.get('research_browser_mode')=='research':
                return
            store.execute("UPDATE research_run SET state='waiting' WHERE run_key=? AND state='queued'",('jobs:'+batch['id'],))
        freeze(store,batch)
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
    batch=store.one("SELECT * FROM daily_batch ORDER BY started DESC LIMIT 1")
    today=datetime.now(TZ).date().isoformat()
    if not batch:
        return {'state':'idle','id':None,'items':[],'today':False}
    batch['today']=batch['day']==today
    bid=batch['id']
    preparing=batch['state'] in ('searching','review')
    batch.update(store.one("""SELECT count(*) searched,
        count(json_extract(j.fit,'$.score')) graded,
        count(i.position) shortlisted,sum(i.approved) selected
        FROM batch_item i JOIN job j ON i.job_id=j.id WHERE batch_id=?
        AND (NOT ? OR i.approved=0)""",(bid,preparing)))
    batch['sources']=store.one("""SELECT count(*) checked,count(last_error) errors FROM source
        WHERE last_checked BETWEEN ? AND ? AND NOT saic_job(name,locator,'','','')""",
        (batch['started'],batch['ended'] or now()))
    items=store.rows(f"""SELECT j.id,j.company,j.title,j.location,j.url,j.posted_at,j.created_at,j.status,
        j.salary_min,j.salary_max,j.salary_period,j.currency,
        json_extract(j.fit,'$.score') score,json_extract(j.fit,'$.summary') summary,
        i.position,i.bonus,i.date_source,i.approved,
        {GROUP_SQL} stage,j.submission_state,
        EXISTS(SELECT 1 FROM event e WHERE e.job_id=j.id AND e.kind='submitting' AND e.created_at>=?) attempted,
        (SELECT e.kind FROM event e WHERE e.job_id=j.id AND e.created_at>=?
         AND e.kind IN ('submitting','submission_prevented','submission_rejected')
         ORDER BY e.created_at DESC,e.rowid DESC LIMIT 1) last_submission
        FROM batch_item i JOIN job j ON i.job_id=j.id WHERE batch_id=?
        AND (position IS NOT NULL OR approved=1) ORDER BY position,j.id""",(batch['started'],batch['started'],bid))
    profile=store.get('profile',{})
    for item in items:
        item['pay_band']=compensation.band(item,profile)
        item['date']=rank(item,batch['started'])[2]
    if preparing:
        batch['items']=[r for r in items if r['position'] is not None]
    else:
        batch['items']=[r for r in items if r['approved']]
    batch['confirmed']=sum(r['submission_state'] in ('confirmed','confirmed_manual') for r in batch['items'])
    batch['attempted']=sum(r['attempted'] for r in batch['items'])
    batch['blocked']=sum(r['stage'] in ('agent_issue','needs_input','review','networking_hold','unconfirmed') for r in batch['items'])
    batch['failures']=store.one("""SELECT count(*) n FROM run WHERE created_at>=? AND created_at<=?
            AND kind IN ('evaluate','scan','import') AND state IN ('failed','waiting')""",(batch['started'],batch['ended'] or now()))['n']
    batch['failures']+=store.one("SELECT count(*) n FROM research_run WHERE run_key=? AND state IN ('waiting','failed')",('jobs:'+bid,))['n']
    return batch

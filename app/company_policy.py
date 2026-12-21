"""Atomic per-employer daily submission cap, using Eastern calendar days."""
import json
import re
from functools import lru_cache
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from .store import now, dump


def company_key(name):
    words=re.sub(r'[^a-z0-9]+',' ',name.casefold()).split()
    while words and words[-1] in {'inc','llc','ltd','limited','corp','corporation'}: words.pop()
    return ' '.join(words)


def excluded(profile,job):
    names={company_key(v) for v in re.split(r'[,;\n]',profile.get('employer_exclusions','')) if v.strip()}
    key=company_key(job['company'])
    if key in names:return True
    if 'saic' in names:
        from .saic import job_number
        return key=='science applications international' or any(job_number(job.get(k,'')) for k in ('url','apply_url'))
    return False


def day_window(stamp):
    start=datetime.fromtimestamp(stamp,ZoneInfo('America/New_York')).replace(hour=0,minute=0,second=0,microsecond=0)
    return start.timestamp(),(start+timedelta(days=1)).timestamp()


def role_keys(job):
    from .discovery import job_key
    keys=set()
    for value in (job['url'],job['apply_url']):
        if value:
            try:keys.add(job_key(value))
            except ValueError:continue
    return keys


HISTORY_SQL = """WITH submitted AS (
    SELECT job_id,max(created_at) AS stamp FROM event WHERE kind='submitting' GROUP BY job_id
)
SELECT j.id,j.company,coalesce(e.stamp,j.applied_at,j.created_at) stamp
FROM job j LEFT JOIN submitted e ON e.job_id=j.id
WHERE e.job_id IS NOT NULL OR j.submission_state<>'none' OR j.applied_at IS NOT NULL"""


@lru_cache(maxsize=2048)
def _preview_keys(url, apply_url):
    return role_keys({'url':url,'apply_url':apply_url})


def preview(store, job_id):
    """Project the historical slot upsert without taking the writer lock."""
    with store.snapshot_connection() as con:
        slots={r['job_id']:(r['company_key'],r['created_at']) for r in con.execute("SELECT * FROM company_slot")}
        for row in con.execute(HISTORY_SQL):
            old=slots.get(row['id'])
            slots[row['id']]=(company_key(row['company']),max(row['stamp'],old[1]) if old else row['stamp'])
        return _check(store,job_id,con,False,slots)


def check(store,job_id,*,reserve=False,connection=None):
    if connection is None:
        with store.connect(True) as con:return check(store,job_id,reserve=reserve,connection=con)
    seed_history(store,connection=connection)
    return _check(store,job_id,connection,reserve,None)


def _check(store,job_id,con,reserve,slots):
    stamp=now();start,end=day_window(stamp)
    job=con.execute('SELECT * FROM job WHERE id=?',(job_id,)).fetchone()
    if not job:return {'allowed':False,'reason':'Application no longer exists.','until':None}
    from .saic_review import belongs
    if belongs(dict(job)):return {'allowed':False,'reason':'SAIC applications are manual only.','until':None}
    profile=con.execute("SELECT value FROM setting WHERE key='profile'").fetchone()
    if excluded(json.loads(profile[0]) if profile else {},dict(job)):return {'allowed':False,'reason':'This employer is excluded from the job bot.','until':None}
    from .networking import referral_label,referral_score_ready
    label=referral_label(store,dict(job))
    if label:
        scored_job=dict(job);scored_job['fit']=json.loads(job['fit'])
        if not referral_score_ready(store,scored_job):return {'allowed':False,'reason':'The role has not met the referral fit-score threshold.','until':None}
        release=con.execute("SELECT value FROM setting WHERE key=?",('referral_release:'+job_id,)).fetchone()
        hold=con.execute('SELECT state FROM networking_job WHERE job_id=?',(job_id,)).fetchone()
        if not release or json.loads(release[0])!=label or not hold or hold['state']!='released':return {'allowed':False,'reason':'Existing referral hold must be explicitly released before applying.','until':None}
    key=company_key(job['company'])
    if not key:return {'allowed':False,'reason':'Identify the employer before applying.','until':None}
    # The same role can appear under a different board URL; a shared verified
    # posting/application URL is evidence of a duplicate, a shared title is not.
    identities=role_keys(job)
    if identities:
        if slots is None:
            others=con.execute("SELECT j.url,j.apply_url FROM job j WHERE j.id<>? AND (j.submission_state<>'none' OR j.applied_at IS NOT NULL OR EXISTS(SELECT 1 FROM company_slot s WHERE s.job_id=j.id))",(job_id,))
            duplicate=any(identities & role_keys(other) for other in others)
        else:
            others=con.execute("SELECT url,apply_url FROM job WHERE id<>? AND id IN (SELECT value FROM json_each(?))",(job_id,dump(list(slots))))
            duplicate=any(identities & _preview_keys(r['url'],r['apply_url']) for r in others)
        if duplicate:return {'allowed':False,'reason':'This role already has an application or submission attempt. Reconcile that record before applying again.','until':None}
    from . import reposts
    if reposts.find(con, dict(job), submitted=True):
        return {'allowed':False,'reason':'A matching repost already has an application or submission attempt. Reconcile it before applying.','until':None}
    if slots is None:
        slot=con.execute('SELECT created_at FROM company_slot WHERE job_id=?',(job_id,)).fetchone()
        continuing=slot and start<=slot[0]<end
        used=con.execute('SELECT count(*) FROM company_slot WHERE company_key=? AND created_at>=? AND created_at<?',(key,start,end)).fetchone()[0]
    else:
        continuing=job_id in slots and start<=slots[job_id][1]<end
        used=sum(k==key and start<=t<end for k,t in slots.values())
    if continuing:
        return {'allowed':True,'reason':'Continuing today’s existing application slot.','until':None}
    row=con.execute("SELECT value FROM setting WHERE key='preferences'").fetchone()
    prefs=json.loads(row[0]) if row else {}
    cap=0 if prefs.get('daily_volume_uncapped',False) else max(1,min(10,int(prefs.get('company_daily_limit',10))))
    if cap and used>=cap:return {'allowed':False,'reason':f'Today’s limit of {cap} applications to this employer is reached. Resets at midnight Eastern time.','until':end}
    if reserve:
        con.execute('INSERT INTO company_slot VALUES(?,?,?) ON CONFLICT(job_id) DO UPDATE SET company_key=excluded.company_key,created_at=excluded.created_at',(job_id,key,stamp))
    return {'allowed':True,'reason':f'{used} employer application slots used today; no daily cap.' if not cap else f'{used} of {cap} employer application slots used today.','until':None}


def seed_history(store,*,connection=None):
    if connection is None:
        with store.connect(True) as con:return seed_history(store,connection=con)
    # A completed job rarely changes. Avoid rewriting every historical slot
    # during each submission, while keeping newer reservations authoritative.
    connection.executemany("""INSERT INTO company_slot VALUES(?,?,?)
        ON CONFLICT(job_id) DO UPDATE SET company_key=excluded.company_key,
            created_at=max(company_slot.created_at,excluded.created_at)
        WHERE company_slot.company_key IS NOT excluded.company_key
           OR company_slot.created_at<excluded.created_at""",
        ((r['id'],company_key(r['company']),r['stamp']) for r in connection.execute(HISTORY_SQL)))


def migrate_daily_policy(store):
    """Retire preparation-time reservations and old delays once, preserving history."""
    with store.connect(True) as con:
        if con.execute("SELECT 1 FROM setting WHERE key='company_daily_policy_v1'").fetchone():return
        row=con.execute("SELECT value FROM setting WHERE key='preferences'").fetchone()
        prefs=json.loads(row[0]) if row else {}
        prefs.pop('company_cooldown_days',None);prefs.pop('company_monthly_limit',None)
        prefs['company_daily_limit']=10
        con.execute("INSERT OR REPLACE INTO setting VALUES('preferences',?)",(dump(prefs),))
        con.execute('DELETE FROM company_slot')
        seed_history(store,connection=con)
        con.execute("UPDATE run SET available_at=?,error=NULL WHERE kind='apply' AND state='queued' AND (error LIKE 'Waiting between applications at this employer%' OR error LIKE 'Employer application limit reached%' OR error LIKE 'Another application at this employer%' OR error LIKE 'A stronger eligible opening at this employer%')",(now(),))
        con.execute("INSERT INTO setting VALUES('company_daily_policy_v1','true')")

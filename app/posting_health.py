"""Resolve missing-board warnings against the exact public employer posting."""
import asyncio
import json
import re
import httpx
from .net import fetch, plain
from .store import now

SCHEMA = '''CREATE TABLE IF NOT EXISTS posting_check(
 job_id TEXT PRIMARY KEY REFERENCES job(id), state TEXT NOT NULL DEFAULT 'pending',
 checked_at REAL, next_check REAL NOT NULL DEFAULT 0, attempts INTEGER NOT NULL DEFAULT 0,
 reason TEXT NOT NULL DEFAULT '', evidence TEXT NOT NULL DEFAULT '[]');'''
ACTIVE = ('saved','discovered','review','matched','queued','needs_you')


def flag(store, job_id):
    store.execute("INSERT OR IGNORE INTO posting_check(job_id) VALUES(?)", (job_id,))
    row=store.one('SELECT * FROM posting_check WHERE job_id=?',(job_id,))
    if row['next_check']<=now() and row['state']!='closed':
        store.enqueue('posting_check',job_id,priority=-5)


def schedule(store):
    rows=store.rows("SELECT id FROM job WHERE archived=0 AND submission_state='none' AND status IN ('saved','discovered','review','matched','queued','needs_you') AND (json_extract(fit,'$.posting_available')=0 OR id IN (SELECT job_id FROM task WHERE state='open' AND body LIKE '%no longer listed%'))")
    for row in rows:flag(store,row['id'])
    for row in store.rows("SELECT p.job_id FROM posting_check p JOIN job j ON j.id=p.job_id WHERE p.state IN ('pending','unknown') AND p.next_check<=? AND j.submission_state='none' AND j.archived=0 AND j.status IN ('saved','discovered','review','matched','queued','needs_you')",(now(),)):
        flag(store,row['job_id'])


async def probe(job):
    from .discovery import fetch_source
    source=job['source'];key=job['external_key'];evidence=[]
    async def get(url):
        evidence.append(url)
        try:return await fetch(url)
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code in (404,410) and str(exc.response.url).rstrip('/')==url.rstrip('/'):return None
            raise
    if source.startswith('greenhouse:') and re.fullmatch(r'greenhouse:\d+',key):
        board=source.split(':',1)[1]
        if not re.fullmatch(r'[\w-]+',board):raise ValueError('Invalid employer board')
        response=await get(f'https://boards-api.greenhouse.io/v1/boards/{board}/jobs/{key.split(":",1)[1]}')
        if response is None:return 'closed','Employer ATS confirms the posting is closed.',evidence
        if str(response.json().get('id'))!=key.split(':',1)[1]:raise ValueError('Posting identity changed')
        return 'available','The exact employer posting is still available.',evidence
    if source.startswith('ashby:') and re.fullmatch(r'ashby:[a-f0-9-]{36}',key):
        board=source.split(':',1)[1]
        if not re.fullmatch(r'[\w-]+',board):raise ValueError('Invalid employer board')
        jobs=await fetch_source({'kind':'ashby','locator':board,'name':job['company']})
        evidence.append(f'https://api.ashbyhq.com/posting-api/job-board/{board}')
        if any(j['external_key']==key for j in jobs):return 'available','The employer still lists this posting.',evidence
        response=await get(f'https://jobs.ashbyhq.com/{board}/{key.split(":",1)[1]}')
        if response is None:return 'closed','Posting is absent from the board and its exact page is closed.',evidence
        # An unlisted Ashby page may still accept applications; a shell is not proof.
        return 'unknown','Posting is unlisted; its page does not establish whether applications remain open.',evidence
    if source.startswith(('lever:','lever_eu:')) and key.startswith('lever:'):
        kind,board=source.split(':',1);number=key.split(':',1)[1]
        if not re.fullmatch(r'[\w-]+',board) or not re.fullmatch(r'[a-f0-9-]{36}',number):raise ValueError('Invalid posting identity')
        host='api.eu.lever.co' if kind=='lever_eu' else 'api.lever.co'
        response=await get(f'https://{host}/v0/postings/{board}/{number}')
        if response is None:return 'closed','Employer ATS confirms the posting is closed.',evidence
        if response.json().get('id')!=number:raise ValueError('Posting identity changed')
        return 'available','The exact employer posting is still available.',evidence
    response=await get(job['url'])
    if response is None:return 'unknown','Posting URL is unavailable; closure is not confirmed by the employer ATS.',evidence
    text=plain(response.text)
    if str(response.url).rstrip('/')==job['url'].rstrip('/') and re.search(r'(?:this (?:job|position|role) (?:is no longer available|has been filled|is closed)|no longer accepting applications)',text,re.I):
        return 'closed','The employer page explicitly says applications are closed.',evidence
    return 'unknown','The employer page could not establish whether applications remain open.',evidence


async def check(store,job_id):
    job=store.job(job_id)
    if not job or job['submission_state']!='none' or job['archived'] or job['status'] not in ACTIVE:return
    store.execute('INSERT OR IGNORE INTO posting_check(job_id) VALUES(?)',(job_id,))
    try:state,reason,evidence=await asyncio.wait_for(probe(job),45)
    except (httpx.HTTPError,ValueError,TimeoutError):
        state,reason,evidence='unknown','Employer access is temporarily unavailable; automatic checks will retry.',[job['url']]
    stamp=now()
    with store.connect(True) as c:
        current=c.execute('SELECT * FROM job WHERE id=?',(job_id,)).fetchone()
        if not current:return
        if c.execute("SELECT 1 FROM run WHERE job_id=? AND state='running' AND kind IN ('apply','evaluate','network_score')",(job_id,)).fetchone():return
        if c.execute("SELECT 1 FROM research_run WHERE job_id=? AND state='running'",(job_id,)).fetchone():return
        if current['submission_state']!='none' or current['archived'] or current['status'] not in ACTIVE:return
        c.execute('UPDATE posting_check SET state=?,checked_at=?,next_check=?,attempts=attempts+1,reason=?,evidence=? WHERE job_id=?',
                  (state,stamp,stamp+(min(7*86400,21600*2**min(c.execute('SELECT attempts FROM posting_check WHERE job_id=?',(job_id,)).fetchone()[0],5)) if state=='unknown' else 86400),reason,json.dumps(evidence),job_id))
        fit=json.loads(current['fit'])
        if state=='closed':
            fit.update(posting_available=False,decision='skip',summary=reason)
            c.execute("UPDATE job SET status='skipped',fit=?,updated_at=? WHERE id=?",(json.dumps(fit),stamp,job_id))
            c.execute("UPDATE run SET state='cancelled',updated_at=? WHERE job_id=? AND state IN ('queued','waiting') AND kind IN ('apply','evaluate','network_score')",(stamp,job_id))
            c.execute("UPDATE research_run SET state='cancelled',updated_at=? WHERE job_id=? AND state IN ('queued','waiting')",(stamp,job_id))
            c.execute("UPDATE networking_job SET state='released',reason=?,released_at=?,updated_at=? WHERE job_id=?",(reason,stamp,stamp,job_id))
            c.execute("UPDATE task SET state='done',resolved_at=?,updated_at=? WHERE job_id=? AND state='open' AND kind IN ('review','browser','networking','posting')",(stamp,stamp,job_id))
        elif state=='available':
            fit['posting_available']=True
            fit['concerns']=[v for v in fit.get('concerns',[]) if 'no longer listed' not in v.lower()]
            if 'no longer listed' in fit.get('summary','').lower():fit['summary']='Posting verified open; existing fit review remains unchanged.'
            c.execute('UPDATE job SET fit=?,updated_at=? WHERE id=?',(json.dumps(fit),stamp,job_id))
            c.execute("UPDATE task SET state='done',resolved_at=?,updated_at=? WHERE job_id=? AND state='open' AND (kind='posting' OR body LIKE '%no longer listed%')",(stamp,stamp,job_id))
    store.event('posting_checked',reason,job_id,{'state':state,'evidence':evidence})
    attempts=store.one('SELECT attempts FROM posting_check WHERE job_id=?',(job_id,))['attempts']
    if state=='unknown' and attempts>=3:
        store.task('posting','Posting availability unclear','Three checks could not confirm whether this opening remains available. Automatic checks will continue.',job_id,key='posting:'+job_id)


def observed_block(store,job_id,kind,reason,evidence,location=''):
    if kind not in ('closed','location'):raise ValueError('Unsupported posting outcome')
    stamp=now()
    with store.connect(True) as c:
        row=c.execute('SELECT * FROM job WHERE id=?',(job_id,)).fetchone()
        if not row or row['submission_state']!='none' or row['archived'] or row['status'] not in ACTIVE+('applying',):return False
        fit=json.loads(row['fit']);fit.update(decision='skip',summary=reason)
        if kind=='closed':fit['posting_available']=False
        else:fit['eligible_location']='no'
        requirements=json.loads(row['requirements']);requirements['observed_posting']={'kind':kind,'checked_at':stamp,'evidence':evidence}
        c.execute("UPDATE job SET status='skipped',fit=?,requirements=?,location=?,updated_at=? WHERE id=?",(json.dumps(fit),json.dumps(requirements),location or row['location'],stamp,job_id))
        c.execute("UPDATE run SET state='cancelled',updated_at=? WHERE job_id=? AND state IN ('queued','waiting','staged') AND kind IN ('apply','evaluate','network_score')",(stamp,job_id))
        c.execute("UPDATE research_run SET state='cancelled',updated_at=? WHERE job_id=? AND state IN ('queued','waiting')",(stamp,job_id))
        c.execute("UPDATE networking_job SET state='not_eligible',reason=?,updated_at=? WHERE job_id=?",(reason,stamp,job_id))
        c.execute("UPDATE task SET state='done',resolved_at=?,updated_at=? WHERE job_id=? AND state='open' AND kind IN ('review','browser','networking','posting')",(stamp,stamp,job_id))
        if kind=='closed':
            c.execute("INSERT INTO posting_check(job_id,state,checked_at,next_check,reason,evidence) VALUES(?,'closed',?,?,?,?) ON CONFLICT(job_id) DO UPDATE SET state='closed',checked_at=excluded.checked_at,next_check=excluded.next_check,reason=excluded.reason,evidence=excluded.evidence",(job_id,stamp,stamp+86400,reason,json.dumps(evidence)))
    store.event('posting_observed',reason,job_id,{'kind':kind,'evidence':evidence})
    return True

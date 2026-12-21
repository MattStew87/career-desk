"""One Eastern morning scan. Only screened, graded jobs enter manual review."""
import asyncio
from datetime import datetime, timedelta
from hashlib import sha256
import logging
import re
from zoneinfo import ZoneInfo

import httpx

from . import saic
from .store import dump, now, uid

TZ = ZoneInfo('America/New_York')
SQL = 'saic_job(j.company,j.url,j.apply_url,j.external_key,j.source)'
EMPLOYER = re.compile(r'^(?:s\.?a\.?i\.?c\.?|science applications international(?: corporation)?)(?:\W|$)', re.I)
MINIMUM = re.compile(r'^Minimum Clearance Required:[ \t]*(.+)$', re.I | re.M)
OBTAIN = re.compile(r'^Clearance Level Must Be Able to Obtain:[ \t]*(.+)$', re.I | re.M)


def identity(company,url='',apply_url='',external_key='',source=''):
    if EMPLOYER.match((company or '').strip()) or (external_key or '').startswith(saic.key('')):
        return True
    if (source or '').lower() in ('saic','careers:saic'):
        return True
    for value in (url,apply_url,(source or '').removeprefix('careers:')):
        if value and ('saic.com' in value.lower() or saic.HOST in value.lower()):
            try:
                if saic.is_posting(value) or saic.is_board(value):return True
            except ValueError:
                continue
    return False


def belongs(job):
    return identity(*(job.get(k) for k in ('company','url','apply_url','external_key','source')))


def protected(db,jid):
    return bool(db.execute(f'SELECT 1 FROM job j WHERE j.id=? AND {SQL}',(jid,)).fetchone())


def dedicated(source):
    return identity(source.get('name'),source['locator'])


def clearance(description):
    minimum=MINIMUM.search(description)
    obtain=OBTAIN.search(description)
    info=[f'Required: {minimum[1].strip()}' if minimum else 'Required: unspecified']
    if obtain and obtain[1].strip().lower() not in ('none','n/a'):
        info.append('Must be able to obtain: '+obtain[1].strip())
    return ' · '.join(info)


def requires_clearance(description):
    minimum=MINIMUM.search(description)
    if minimum and minimum[1].strip().lower() not in ('none','n/a','not required'):
        return True
    return bool(re.search(r'\b(?:must (?:currently )?(?:possess|have|hold)|requires?) (?:an? )?(?:active|current) [^.\n]{0,60}clearance\b',description,re.I))


def next_run(stamp):
    local=datetime.fromtimestamp(stamp,TZ)
    morning=local.replace(hour=9,minute=0,second=0,microsecond=0)
    return (morning if local<morning else morning+timedelta(days=1)).timestamp()


def history(db):
    rows=db.execute(f'SELECT j.url,j.apply_url,j.external_key,j.title,j.description FROM job j WHERE {SQL}')
    return {saic.requisition(dict(r)) for r in rows}


async def screen(store,ai,jobs):
    from . import matching,roles
    from .profile import Profile
    profile=Profile(**store.get('profile',{})).model_dump()
    with store.connect() as db:
        known=history(db)
    seen=set()
    accepted={}
    for job in jobs:
        number=saic.job_number(job['url'])
        if not number or job['external_key']!=saic.key(number):
            raise ValueError('Invalid official SAIC posting')
        if number in seen or number in known:continue
        seen.add(number)
        if (requires_clearance(job['description']) or not roles.title_candidate(job['title'], adjacent=False)
                or not roles.plausible(job, adjacent=False)
                or matching.hard_exclusion(job,profile)):
            continue
        # The private cache retains below-threshold decisions without adding them to Applications.
        key='saic_grade:'+number
        fingerprint=sha256(dump([job,profile]).encode()).hexdigest()
        cached=store.get(key,{})
        if cached.get('fingerprint')==fingerprint:
            result=cached['fit']
        else:
            if store.get('provider_cooldown',{}).get('until',0)>now():
                raise RuntimeError('Provider cooldown')
            fields={'salary_min':None,'salary_max':None,'currency':'USD','salary_period':'year',**job}
            result=await matching.grade(store,ai,fields,profile,manual_review=True)
            result.pop('networking',None)
            store.set(key,{'fit':result,'fingerprint':fingerprint})
        if result['score']>=75 and result['decision'] in ('match','review'):
            accepted[number]=(job,result)
    return accepted


def publish(store,source,accepted,count):
    stamp=now()
    with store.connect(True) as db:
        if not db.execute('SELECT 1 FROM source WHERE id=? AND enabled=1 AND locator=?',
                          (source['id'],source['locator'])).fetchone():
            return
        known=history(db)
        for number,(job,fit) in accepted.items():
            if number in known:continue
            jid=uid()
            db.execute("""INSERT INTO job(id,external_key,company,title,url,apply_url,description,location,
                source,status,salary_min,salary_max,currency,salary_period,fit,requirements,answers,notes,
                created_at,updated_at,last_seen,posted_at,submission_state)
                VALUES(?,?,'SAIC',?,?,?,?,?,?,'review',?,?,?,?,?,?,'{}','',?,?,?,?,'none')""",
                (jid,job['external_key'],job['title'],job['url'],job['url'],job['description'],job['location'],
                 job['source'],fit['salary_min'],fit['salary_max'],fit['currency'],fit['salary_period'],dump(fit),
                 dump({'clearance':clearance(job['description'])}),stamp,stamp,stamp,job.get('posted_at')))
            db.execute('INSERT INTO event VALUES(?,?,?,?,?,?)',
                       (uid(),jid,'evaluated',fit['summary'],dump({'requisition':number}),stamp))
        db.execute('UPDATE source SET last_checked=?,last_error=NULL,count=? WHERE id=?',(stamp,count,source['id']))
        db.execute("INSERT OR REPLACE INTO setting VALUES('saic_last_success',?)",(dump(stamp),))


async def run_due(store,ai):
    stamp=now()
    due=store.get('saic_next_scan')
    if not due:
        store.set('saic_next_scan',next_run(stamp))
        return
    if stamp<due:return
    # The worker owns an exclusive process lock. Reserve today before the first await.
    store.set('saic_next_scan',next_run(stamp))
    source=next((s for s in store.rows("SELECT * FROM source WHERE enabled=1 AND kind='careers'")
                 if saic.is_board(s['locator'])),None)
    if not source:return
    phase='fetching postings'
    try:
        jobs=await asyncio.wait_for(saic.fetch_jobs(),300)
        if not jobs:raise ValueError('Empty board')
        phase='grading'
        accepted=await asyncio.wait_for(screen(store,ai,jobs),3600)
        phase='saving results'
        publish(store,source,accepted,len(jobs))
    except (Exception,asyncio.CancelledError) as exc:
        reason=type(exc).__name__
        if isinstance(exc,httpx.HTTPStatusError):reason=f'HTTP {exc.response.status_code}'
        elif phase=='fetching postings' and isinstance(exc,ValueError):reason+=' '+str(exc)[:140]
        message=f'SAIC {phase}: {reason}. Previous results kept.'
        store.execute('UPDATE source SET last_checked=?,last_error=? WHERE id=?',(now(),message,source['id']))
        store.event('saic_scan_failed',message)
        if isinstance(exc,asyncio.CancelledError):raise


async def clock(store,ai):
    while True:
        try:
            await run_due(store,ai)
            delay=min(60,max(1,store.get('saic_next_scan')-now()))
        except Exception:
            logging.exception('SAIC scheduling failed')
            delay=60
        await asyncio.sleep(delay)

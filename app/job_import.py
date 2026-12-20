"""Import alert postings through public feeds or the signed-in read-only browser."""
import asyncio,json,re
from html import escape
from urllib.parse import urlsplit
import httpx
from . import discovery,matching
from .job_links import posting_url,board_job_key
from .research_access import board_host,ResearchUnavailable
from .store import now


def browser_posting(page):
    if page.get('status',200)>=400:raise ResearchUnavailable('The job page returned HTTP '+str(page['status']))
    data=page.get('job_data',{});url=posting_url(page['url'])
    html=''.join('<script type="application/ld+json">'+raw+'</script>' for raw in data.get('json_ld',[]))
    html+='<h1>'+escape(data.get('title') or page.get('title',''))+'</h1><main>'+escape(data.get('description') or page.get('text',''))+'</main>'
    job=discovery.parse_job_page(url,html)
    job['company']=job['company'] or data.get('company','').strip()
    job['location']=job.get('location') or data.get('location','').strip()
    if not job['title'] or not job['company'] or len(job['description'])<100:
        raise ResearchUnavailable('The job page did not expose a reliable title, employer and full description; review the posting')
    buttons=' '.join(data.get('buttons',[]))
    method='quick_apply' if (data.get('quick_apply') or re.search(r'\b(?:easy apply|quick apply|apply on indeed)\b',buttons,re.I)) and board_host(url) else 'unknown' if board_host(url) else 'employer_site'
    return job,method


def existing_job(store,url):
    jid=_existing_job(store,url)
    if jid and store.get('daily_sessions') and store.one("""
        SELECT 1 FROM retired_job WHERE job_id=? UNION ALL
        SELECT 1 FROM batch_item WHERE job_id=? GROUP BY job_id HAVING max(position) IS NULL
    """,(jid,jid)):
        return None
    return jid


def _existing_job(store,url):
    key=discovery.job_key(url)
    found=store.one('SELECT id FROM job WHERE external_key=? OR url=?',(key,url))
    if found:return found['id']
    # Older records used complete tracking URLs instead of stable board IDs.
    if board_job_key(url):
        for row in store.rows('SELECT id,url FROM job WHERE url<>\'\''):
            try:
                if board_job_key(row['url'])==key:return row['id']
            except ValueError:continue
    found=store.one("SELECT job_id FROM event WHERE kind='job_alert_import' AND json_extract(details,'$.source_url')=? AND job_id IS NOT NULL LIMIT 1",(url,))
    return found['job_id'] if found else None


async def import_posting(store,research,payload,*,reader=None,prefetched=None):
    source=payload['url'];url=posting_url(source);mid=payload.get('message_id')
    if mid:
        msg=store.one('SELECT body FROM message WHERE id=?',(mid,))
        if not msg or source not in msg['body']:raise ValueError('The job link is not present in its source email')
    jid=existing_job(store,url)
    method='already_recorded';job=None
    pages={url:prefetched} if prefetched else {}
    async def read(target):
        if target in pages:return pages[target]
        if store.get('research_browser_mode','manual')!='research':
            raise ResearchUnavailable('Finish browser sign-in and select I’m signed back in to resume the email import')
        pages[target]=await reader(target) if reader else await research.client.call('read',url=target)
        return pages[target]
    async def retrieve():
        if board_host(url):return browser_posting(await read(url))
        try:
            result=await discovery.import_url(url)
            if result.get('company'):return result,'employer_site'
        except (httpx.HTTPError,ValueError):pass
        return browser_posting(await read(url))
    if not jid:
        job,method=await asyncio.wait_for(retrieve(),120)
        # Prefer an actual external posting, not generic careers links or guessed URLs.
        if board_host(job['url']):
            page=await read(url)
            from urllib.parse import parse_qs
            targets=[]
            for link in page.get('links',[]):
                target=link['url']
                if board_host(target) and '/redir/' in target:target=parse_qs(urlsplit(target).query).get('url',[target])[0]
                if not board_host(target) and re.search(r'\bapply\b',link.get('label',''),re.I):targets.append(target)
            for target in list(dict.fromkeys(targets))[:2]:
                try:
                    external=await discovery.import_url(target)
                    normalize=lambda value:re.sub(r'\W+',' ',value.casefold()).strip()
                    if normalize(external.get('company',''))!=normalize(job['company']) or normalize(external.get('title',''))!=normalize(job['title']):continue
                    job=external;method='employer_site';break
                except (httpx.HTTPError,ValueError):continue
        from .saic_review import belongs
        if belongs(job):return None
        jid=existing_job(store,job['url'])
        if not jid:
            from .location_policy import blocker
            from .roles import ml_exclusion
            from . import compensation
            profile=store.get('profile',{})
            role_reason=ml_exclusion(job)
            pay_excluded=compensation.band(job,profile)=='below_minimum'
            reason=role_reason or pay_excluded or blocker(job,profile)
            if reason and (mid or payload.get('source')=='research'):
                store.execute('''INSERT INTO research_listing(url,title,source,state,checked_at)
                    VALUES(?,?,?,?,?) ON CONFLICT(url) DO UPDATE SET
                    state=excluded.state,checked_at=excluded.checked_at''',
                    (url,job['title'],urlsplit(url).hostname,'role_excluded' if role_reason else 'pay_excluded' if pay_excluded else 'location_excluded',now()))
                return None
            job['status']='discovered'
            job['source']='email' if mid else payload.get('source',job.get('source','manual'))
            jid,new=store.upsert_job(job)
            if new:store.enqueue('evaluate',jid,priority=matching.evaluation_priority(job))
    # Many jobs can originate from one alert, so keep associations in source events.
    if not store.one("SELECT id FROM event WHERE kind='job_alert_import' AND job_id=? AND json_extract(details,'$.source_url')=? AND json_extract(details,'$.message_id') IS ?",(jid,source,mid)):
        label={'quick_apply':'Quick Apply listing','employer_site':'employer application link','unknown':'application route not yet established','already_recorded':'existing job recognized'}[method]
        store.event('job_alert_import',('Job link imported from email' if mid else 'Job link imported')+' · '+label,jid,{'source_url':source,'posting_url':url,'application_method':method,'message_id':mid})
    store.execute("INSERT INTO research_listing(url,title,source,external_url,job_id,state,checked_at) VALUES(?,?,?,?,?,'resolved',?) ON CONFLICT(url) DO UPDATE SET external_url=excluded.external_url,job_id=excluded.job_id,state='resolved',checked_at=excluded.checked_at",(url,store.job(jid)['title'],urlsplit(url).hostname,store.job(jid)['apply_url'],jid,now()))
    return jid


def recoverable_import_site(payload, error, attempts):
    """Only a known board login failure can benefit from reconnecting."""
    reason=error.removeprefix('Research access: ').lower()
    if attempts>=3 or not reason.startswith((
        'sign-in','sign in','finish browser sign-in','open the browser and finish signing in',
        'research browser is unavailable or waiting for sign-in','verification needed',
        'site verification','access denied','rate limited','authentication required','site unavailable')):
        return None
    try:
        host=urlsplit(posting_url(payload['url'])).hostname or ''
    except (KeyError,TypeError,ValueError):
        return None
    if host in ('linkedin.com','www.linkedin.com'):return 'linkedin'
    if re.fullmatch(r'(?:[a-z]+\.)?indeed\.(?:com|co\.uk|ca)',host):return 'indeed'
    return None

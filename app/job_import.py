"""Import alert postings through public feeds or the signed-in read-only browser."""
import asyncio,re
from html import escape
from urllib.parse import urlsplit
import httpx
from . import discovery,matching
from .job_links import posting_url,board_job_key,unrelated_ats_alias
from .regional_boards import unresolved_builtin
from .research_access import board_host,ResearchUnavailable
from .store import dump, now
from .wellfound import host as wellfound_host, safe_postings


def _linkedin_details(page,data):
    """Only use a recognizable job heading and the job-specific section."""
    title=data.get('title','').strip()
    company=data.get('company','').strip()
    tab=re.fullmatch(r'(?:\(\d+\)\s*)?([^|]+?)\s*\|\s*([^|]+?)\s*\|\s*LinkedIn',page.get('title',''),re.I)
    if tab and (not title or title.casefold()==tab[1].casefold()):
        title=tab[1]
        company=company or tab[2]
    description=data.get('description','').strip()
    if not description:
        section=re.search(r'(?im)^\s*About the job\s*$',page.get('text',''))
        if section:
            rest=page['text'][section.end():]
            description=re.split(r'(?im)^\s*(?:About the company|Similar jobs|More jobs|Set alert for similar jobs)\s*$',rest,1)[0].strip()
    return title,company,description


def _linkedin_location(header):
    # The top card can contain publication age, hiring badges and applicant counts.
    badge = r'\b(?:applicants?|applications?|promoted|reposted|posted|ago|actively recruiting|easy apply|just now|yesterday|today)\b'
    return ' · '.join(part.strip() for part in re.split(r'[·•\n]', header)
                      if part.strip() and not re.search(badge, part, re.I))


def browser_posting(page,*,message=None,source=None):
    if page.get('status',200)>=400:raise ResearchUnavailable('The job page returned HTTP '+str(page['status']))
    data=page.get('job_data',{});url=posting_url(page['url'])
    key=board_job_key(url) or ''
    if key.startswith('linkedin:'):
        title,company,description=_linkedin_details(page,data)
    else:
        title=data.get('title') or page.get('title','')
        company=data.get('company','').strip()
        description=data.get('description') or page.get('text','')
    html=''.join('<script type="application/ld+json">'+raw+'</script>' for raw in data.get('json_ld',[]))
    html+='<h1>'+escape(title)+'</h1><main>'+escape(description)+'</main>'
    try:job=discovery.parse_job_page(url,html,visible_company=company)
    except ValueError:
        raise ResearchUnavailable('The job page did not expose a full description') from None
    job['company']=job['company'] or company
    location = data.get('location','').strip()
    job['location']=job.get('location') or (_linkedin_location(location) if key.startswith('linkedin:') else location)
    if key.startswith('linkedin:') and data.get('arrangement') and not re.search(r'\b(?:remote|hybrid|on[- ]site)\b',job['location'],re.I):
        job['location']=' · '.join(v for v in (job['location'],data['arrangement']) if v)
    if message and source and key.startswith('linkedin:') and board_job_key(source) == key:
        from .alert_import import linkedin_fields
        fields = linkedin_fields(message, source, job['title'], job['company'])
        missing_fields = {name: value for name, value in fields.items() if not job.get(name)}
        job.update(missing_fields, alert_fields=sorted(missing_fields))
    missing=[name for name in ('title','company','description') if not job[name] or (name=='description' and len(job[name])<100)]
    if missing:
        raise ResearchUnavailable('The job page did not expose a reliable '+', '.join(missing))
    buttons={' '.join(label.split()).casefold() for label in data.get('buttons',[])}
    method='unknown' if board_host(url) or key.startswith('handshake:') else 'employer_site'
    if key.startswith('linkedin:') and 'easy apply' in buttons:
        method='quick_apply'
    if key.startswith('indeed:') and (buttons & {'quick apply','apply on indeed'} or
                                     data.get('indeed_job_id')==key.split(':',1)[1]):
        method='quick_apply'
    native=key or (wellfound_host(url) and re.fullmatch(r'/jobs/\d+(?:-[\w-]+)?',urlsplit(url).path))
    if native and url.startswith('https://') and (method=='quick_apply' or buttons & {'apply','apply now'}):
        job['apply_url']=url
        job['provenance']['apply_url']='browser.apply_control'
    return job,method


def existing_job(store,url,*,refreshed=False):
    """Resolve aliases by indexed identity. Only unpicked overflow can re-enter."""
    url=posting_url(url)
    key=discovery.job_key(url)
    row=store.one("""
        WITH found(id,origin) AS (
          SELECT id,'exact' FROM job WHERE url=?
          UNION ALL SELECT job_id,'exact' FROM posting_identity WHERE identity=?
          UNION ALL SELECT id,'exact' FROM job WHERE external_key=?
          UNION ALL SELECT job_id,'copy' FROM posting_identity WHERE identity=(
              SELECT 'copy:'||id||':'||? FROM daily_batch WHERE state='searching')
          UNION ALL SELECT job_id,'history' FROM research_listing WHERE url=? AND job_id IS NOT NULL
          UNION ALL SELECT job_id,'history' FROM event WHERE kind='job_alert_import'
            AND json_extract(details,'$.source_url')=? AND job_id IS NOT NULL
          LIMIT 1
        )
        SELECT j.id,j.source,j.submission_state,j.applied_at,j.url,j.apply_url,
          f.origin,
          f.origin='history' AND EXISTS(SELECT 1 FROM daily_batch b JOIN posting_identity p
              ON p.identity='copy:'||b.id||':'||? WHERE p.job_id=f.id) past_copy,
          CASE WHEN j.archived AND j.submission_state='none' AND j.applied_at IS NULL
          AND j.status!='skipped' AND (
            (r.job_id IS NOT NULL AND r.replacement IS NULL) OR (
              EXISTS(SELECT 1 FROM batch_item WHERE job_id=j.id) AND NOT EXISTS(
                SELECT 1 FROM batch_item i JOIN daily_batch b ON b.id=i.batch_id
                WHERE i.job_id=j.id AND (i.position IS NOT NULL OR b.state!='finished'))
            )
          ) THEN 1 ELSE 0 END reusable
        FROM found f LEFT JOIN retired_job r ON r.job_id=f.id JOIN job j ON j.id=coalesce(r.replacement,f.id)
    """,(url,key,key,key,url,url,key))
    if row and (row['past_copy'] or (row['origin']=='copy' and refreshed)):
        return None
    return row['id'] if row and not row['reusable'] and not unrelated_ats_alias(row, key) else None


async def import_posting(store,research,payload,*,reader=None,prefetched=None):
    source=payload['url'];url=posting_url(source);mid=payload.get('message_id');msg=None
    if mid:
        msg=store.one('SELECT sender,body FROM message WHERE id=?',(mid,))
        if not msg or source not in msg['body']:raise ValueError('The job link is not present in its source email')
    jid=existing_job(store,url,refreshed=bool(prefetched))
    method='already_recorded';job=None;new=False
    identity=board_job_key(url) or ''
    handshake=identity.startswith('handshake:')
    def same_posting(target):
        try:return board_job_key(target)==identity
        except ValueError:return False
    pages={url:prefetched} if prefetched else {}
    async def read(target):
        if target in pages:return pages[target]
        if store.get('research_browser_mode','manual')!='research':
            raise ResearchUnavailable('Finish browser sign-in and select I’m signed back in to resume the email import')
        pages[target]=await reader(target) if reader else await research.client.call('read',url=target)
        return pages[target]
    async def retrieve():
        if board_host(url):
            page=await read(url)
            if identity.startswith('linkedin:') and not same_posting(page['url']):
                raise ResearchUnavailable('The listing redirected away from the requested LinkedIn job')
            return browser_posting(page,message=msg,source=source)
        try:
            result=await discovery.import_url(url)
            if result.get('company'):
                if not handshake:return result,'employer_site'
                if result.get('title') and len(result.get('description',''))>=100:
                    return result,'unknown'
        except (httpx.HTTPError,ValueError):pass
        page=await read(url)
        if handshake and not same_posting(page['url']):
            raise ResearchUnavailable('The listing redirected away from the requested Handshake job')
        return browser_posting(page)
    if not jid:
        job,method=await asyncio.wait_for(retrieve(),120)
        # Prefer an actual external posting, not generic careers links or guessed URLs.
        if board_host(job['url']) or (handshake and url in pages):
            page=await read(url)
            from urllib.parse import parse_qs
            targets=[]
            for link in page.get('links',[]):
                target=link['url']
                if handshake and target not in safe_postings(target):continue
                if board_host(target) and '/redir/' in target:target=parse_qs(urlsplit(target).query).get('url',[target])[0]
                if not board_host(target) and re.search(r'\bapply\b',link.get('label',''),re.I):targets.append(target)
            for target in list(dict.fromkeys(targets))[:2]:
                try:
                    external=await discovery.import_url(target)
                    if unresolved_builtin(external):continue
                    normalize=lambda value:re.sub(r'\W+',' ',value.casefold()).strip()
                    if normalize(external.get('company',''))!=normalize(job['company']) or normalize(external.get('title',''))!=normalize(job['title']):continue
                    job=external;method='employer_site';break
                except (httpx.HTTPError,ValueError):continue
        from .saic_review import belongs
        if belongs(job):return None
        if unresolved_builtin(job):
            raise ResearchUnavailable('Built In did not provide a verified employer application link')
        jid=existing_job(store,job['url'],refreshed=True)
        if not jid:
            from .location_policy import blocker
            from . import compensation
            profile=store.get('profile',{})
            reason=matching.hard_exclusion(job,profile) if mid or payload.get('source')=='research' else None
            if reason:
                state='pay_excluded' if reason==compensation.EXCLUDED else 'location_excluded' if reason==blocker(job,profile) else 'role_excluded'
                store.execute('''INSERT INTO research_listing(url,title,source,state,checked_at)
                    VALUES(?,?,?,?,?) ON CONFLICT(url) DO UPDATE SET
                    state=excluded.state,checked_at=excluded.checked_at''',
                    (url,job['title'],urlsplit(url).hostname,state,now()))
                return None
            job['status']='discovered'
            job['source']='email' if mid else payload.get('source',job.get('source','manual'))
            if job.get('alert_fields'):
                job['requirements'] = dump({'alert_fields': job['alert_fields']})
            jid,new=store.upsert_job(job)
            if new:store.enqueue('evaluate',jid,priority=matching.evaluation_priority(job))
    # Many jobs can originate from one alert, so keep associations in source events.
    if not store.one("SELECT id FROM event WHERE kind='job_alert_import' AND job_id=? AND json_extract(details,'$.source_url')=? AND json_extract(details,'$.message_id') IS ?",(jid,source,mid)):
        label={'quick_apply':'Quick Apply listing','employer_site':'employer application link','unknown':'application route not yet established','already_recorded':'existing job recognized'}[method]
        details = {'source_url':source,'posting_url':url,'application_method':method,'message_id':mid}
        if new and job.get('alert_fields'):
            details['alert_fields'] = job['alert_fields']
        store.event('job_alert_import',('Job link imported from email' if mid else 'Job link imported')+' · '+label,jid,details)
    store.execute("INSERT INTO research_listing(url,title,source,external_url,job_id,state,checked_at) VALUES(?,?,?,?,?,'resolved',?) ON CONFLICT(url) DO UPDATE SET external_url=excluded.external_url,job_id=excluded.job_id,state='resolved',checked_at=excluded.checked_at",(url,store.job(jid)['title'],urlsplit(url).hostname,store.job(jid)['apply_url'],jid,now()))
    return jid


def recoverable_import_site(payload, error, attempts):
    """Only a known board login failure can benefit from reconnecting."""
    reason=error.removeprefix('Research access: ').lower()
    if attempts+payload.get('previous_attempts',0)>=3 or not reason.startswith((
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

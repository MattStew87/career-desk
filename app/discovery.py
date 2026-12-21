from __future__ import annotations

import asyncio
import json
import re
import httpx
from contextlib import nullcontext
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html import unescape
from pathlib import Path
from urllib.parse import urlsplit, urljoin, parse_qs
from xml.etree import ElementTree as ET

from bs4 import BeautifulSoup

from .net import canonical_url, fetch, plain
from .posting_page import application_url, employer_page, primary_posting, requisition
from .store import now, uid
from .matching import hard_exclusion, evaluation_priority
from .roles import title_candidate


class ScanPaused(Exception):
    """The unfinished daily scan is resumable after the operator unpauses it."""


class PostingReviewRequired(ValueError):
    """A verified identity/link conflict needs review, not repeated identical retries."""


def close_unavailable_posting(store,job_id,source):
    # Re-read after network I/O; never overwrite a submission or user change.
    with store.connect(True) as c:
        current=c.execute('SELECT * FROM job WHERE id=?',(job_id,)).fetchone()
        if not current or current['submission_state']!='none' or current['archived'] or current['status'] not in ('matched','queued','needs_you'):return False
        fit=json.loads(current['fit']);fit.update(posting_available=False,summary='The employer confirms this posting is no longer available.')
        c.execute("UPDATE job SET status='skipped',fit=?,updated_at=? WHERE id=?",(json.dumps(fit),now(),job_id))
        c.execute("UPDATE task SET state='done',resolved_at=?,updated_at=? WHERE job_id=? AND state='open' AND kind IN ('browser','review','networking')",(now(),now(),job_id))
        c.execute("UPDATE run SET state='cancelled' WHERE job_id=? AND state='queued' AND kind='apply'",(job_id,))
    store.event('posting_closed','Skipped: the employer’s public ATS confirms this job is no longer available.',job_id,{'source':source})
    return False


async def refresh_ashby_availability(store,job):
    from .providers import TemporaryProviderError
    # Board absence alone is insufficient: private/unlisted jobs can stay open.
    url=urlsplit(job['url']);parts=url.path.strip('/').split('/')
    if url.scheme!='https' or url.hostname!='jobs.ashbyhq.com' or len(parts)!=2:return True
    board,number=parts
    if (job['source'].casefold()!=('ashby:'+board).casefold()
            or job['external_key']!='ashby:'+number
            or not re.fullmatch(r'[A-Za-z0-9_-]+',board)
            or not re.fullmatch(r'[a-f0-9-]{36}',number)):return True
    endpoint=f'https://jobs.ashbyhq.com/{board}/{number}'
    try:
        try:
            await fetch(endpoint,accept='text/html')
            return True
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code!=404 or str(exc.response.url)!=endpoint:raise
        board_url=f'https://api.ashbyhq.com/posting-api/job-board/{board}'
        response=await fetch(board_url)
        data=response.json()
        jobs=data.get('jobs') if isinstance(data,dict) else None
        if not isinstance(jobs,list) or any(not isinstance(j,dict) or not j.get('id') for j in jobs):raise ValueError('Invalid employer board')
        if any(j['id']==number for j in jobs):raise PostingReviewRequired('The employer still lists this role, but its official application page returns Not found. A working employer link is needed; no application was sent.')
        return close_unavailable_posting(store,job['id'],[endpoint,board_url])
    except PostingReviewRequired:raise
    except (httpx.HTTPError,ValueError,TimeoutError) as exc:
        raise TemporaryProviderError('The employer board could not be checked. Retrying later.') from exc


async def refresh_application_route(store,job_id):
    """Use the employer's published ATS form, and stop confirmed closed roles."""
    job=store.job(job_id)
    if not job or job['submission_state']!='none':return True
    from .regional_boards import is_builtin, builtin_destination
    if is_builtin(job['url']) or is_builtin(job['apply_url']):
        route=await builtin_destination(job) if is_builtin(job['url']) else ''
        if not route:
            raise PostingReviewRequired('Built In did not provide a working employer application link. No application was sent.')
        if route!=job['apply_url']:
            with store.connect(True) as c:
                changed=c.execute("""UPDATE job SET apply_url=?,updated_at=? WHERE id=? AND url=? AND apply_url=?
                                     AND archived=0 AND submission_state='none' AND status IN ('matched','queued','needs_you')""",
                                  (route,now(),job_id,job['url'],job['apply_url']))
                if not changed.rowcount:return False
            store.event('application_route','Resolved the Built In posting to the external employer application.',job_id)
        return True
    origin=urlsplit(job['url'])
    if origin.hostname in ('primeintellect.one','www.primeintellect.one') and re.fullmatch(r'/careers/[a-f0-9-]{36}',origin.path):
        # The employer explicitly offers a separate Ashby application. Use the
        # published same-posting link instead of its origin-rejecting proxy form.
        number=origin.path.rsplit('/',1)[-1]
        expected=f'https://jobs.ashbyhq.com/PrimeIntellect/{number}/application'
        if job['apply_url']==expected:return True
        try:
            response=await fetch(job['url'],accept='text/html')
        except (httpx.HTTPError,TimeoutError) as exc:
            from .providers import TemporaryProviderError
            raise TemporaryProviderError('The employer application link could not be checked. Retrying later.') from exc
        links={a.get('href') for a in BeautifulSoup(response.text,'html.parser').select('a[href]') if a.get_text(' ',strip=True)=='Continue on Ashby'}
        if links=={expected}:
            store.update_job(job_id,apply_url=expected)
            store.event('application_route','Using the employer-published direct Ashby application for this posting.',job_id,{'source_url':job['url'],'previous_apply_url':job['apply_url'],'apply_url':expected})
        return True
    if (job['source'] or '').startswith('ashby:'):return await refresh_ashby_availability(store,job)
    source=re.fullmatch(r'greenhouse:([A-Za-z0-9_-]+)',job['source'] or '')
    key=re.fullmatch(r'greenhouse:(\d+)',job['external_key'] or '')
    if not source or not key:return True
    board,number=source[1],key[1]
    endpoint=f'https://boards-api.greenhouse.io/v1/boards/{board}/jobs/{number}'
    from .providers import TemporaryProviderError
    try:
        response=await fetch(endpoint)
    except httpx.HTTPStatusError as exc:
        closed=exc.response.status_code==404 and str(exc.response.url)==endpoint
        if not closed:raise TemporaryProviderError('The employer board could not be checked. Retrying later.') from exc
        return close_unavailable_posting(store,job_id,endpoint)
    except (httpx.HTTPError,ValueError,TimeoutError) as exc:
        raise TemporaryProviderError('The employer board could not be checked. Retrying later.') from exc
    data=response.json()
    same_title=' '.join(data.get('title','').split()).casefold()==' '.join(job['title'].split()).casefold()
    renamed=(not same_title and bool(job['description'].strip()) and bool(data.get('content')) and plain(job['description'])==plain(data['content']))
    if str(data.get('id'))!=number or not (same_title or renamed):
        raise PostingReviewRequired('The employer changed this posting. Its identity or requirements must be reviewed before applying; no application was sent.')
    route=f'https://job-boards.greenhouse.io/embed/job_app?for={board}&token={number}'
    with store.connect(True) as c:
        current=c.execute('SELECT submission_state,status,archived FROM job WHERE id=?',(job_id,)).fetchone()
        if current['submission_state']!='none' or current['archived'] or current['status'] not in ('matched','queued','needs_you'):return False
        c.execute('UPDATE job SET apply_url=?,updated_at=? WHERE id=?',(route,now(),job_id))
        if renamed:c.execute('UPDATE job SET title=? WHERE id=? AND title=? AND description=?',(data['title'],job_id,job['title'],job['description']))
    if renamed:store.event('application_repair','Employer renamed this posting; its ID and full description are unchanged.',job_id,{'previous_title':job['title'],'current_title':data['title'],'source':endpoint})
    if route!=job['apply_url']:store.event('application_route','Using the employer’s published ATS application form.',job_id,{'url':route,'source':endpoint})
    return True


def source_from_url(url: str):
    url=canonical_url(url)
    p=urlsplit(url)
    parts=[s for s in p.path.split('/') if s]
    if p.hostname in ('boards.greenhouse.io','job-boards.greenhouse.io') and parts:
        return 'greenhouse',parts[0]
    if p.hostname in ('jobs.lever.co','jobs.eu.lever.co') and parts:
        return ('lever_eu' if p.hostname=='jobs.eu.lever.co' else 'lever'),parts[0]
    if p.hostname=='jobs.ashbyhq.com' and parts: return 'ashby',parts[0]
    return 'careers',url


def job_key(url):
    from . import saic
    if number := saic.job_number(url): return saic.key(number)
    from .job_links import board_job_key
    board_key=board_job_key(url)
    if board_key:return board_key
    p=urlsplit(canonical_url(url))
    match=re.search(r'/(?:jobs|info)/(\d+)',p.path)
    if p.hostname in ('boards.greenhouse.io','job-boards.greenhouse.io') and match: return 'greenhouse:'+match[1]
    if p.hostname == 'jobs.ashbyhq.com':
        return 'ashby:'+p.path.rstrip('/').removesuffix('/application').split('/')[-1]
    if p.hostname in ('jobs.lever.co', 'jobs.eu.lever.co'):
        return 'lever:'+p.path.rstrip('/').removesuffix('/apply').split('/')[-1]
    return canonical_url(url)


def salary_from_json(value):
    if not isinstance(value,dict): return {}
    salary=value.get('value',value)
    if not isinstance(salary,dict):
        if not isinstance(salary,(float,int)):return {}
        salary={'value':salary,'unitText':value.get('unitText')}
    return {'salary_min':salary.get('minValue') or salary.get('value'),'salary_max':salary.get('maxValue') or salary.get('value'),
            'currency':value.get('currency') or '', 'salary_period':str(salary.get('unitText') or '').lower()}


async def import_url(url: str):
    url=canonical_url(url)
    from . import saic
    if number := saic.job_number(url): return (await saic.details([number]))[0]
    kind,locator=source_from_url(url)
    if kind in ('greenhouse','ashby','lever','lever_eu') and job_key(url)!=url:
        board={'kind':kind,'locator':locator,'name':locator}
        postings=await fetch_source(board)
        found=next((j for j in postings if j['external_key']==job_key(url)),None)
        if found:return found
        raise ValueError('This opening is no longer listed on the employer board')
    from .job_links import board_job_key
    identity=board_job_key(url)
    if identity and identity.startswith('handshake:'):
        def same_posting(target):
            try:return board_job_key(target)==identity
            except ValueError:return False
        response=await fetch(url,accept='text/html',allow_url=same_posting)
        if not same_posting(str(response.url)):
            raise ValueError('The listing redirected away from the requested Handshake job')
    else:
        response=await fetch(url,accept='text/html')
    from . import regional_boards
    final=canonical_url(str(response.url))
    if regional_boards.is_builtin(url) and not regional_boards.is_builtin(final):
        raise ValueError('Built In redirected away from the requested listing')
    if regional_boards.is_builtin(final):
        job=await regional_boards.builtin_posting(final,response.text)
    else:
        job=await asyncio.to_thread(parse_job_page,final,response.text,document_url=str(response.url))
    job['discovery_url']=url
    return job


def parse_job_page(url,html,*,visible_company='',document_url=None):
    soup=BeautifulSoup(html,'html.parser')
    node=primary_posting(soup,url,visible_company)
    key=job_key(url)
    job={'url':url,'discovery_url':url,'apply_url':'','external_key':key,'source':'link'}
    if key.startswith(('linkedin:', 'indeed:', 'handshake:')):
        job['platform'],job['posting_id']=key.split(':',1)
    if node:
        org=node.get('hiringOrganization') or {}
        loc=node.get('jobLocation') or []
        locations=[]
        for place in (loc if isinstance(loc,list) else [loc]):
            if not isinstance(place,dict):continue
            addr=place.get('address') or {}
            if isinstance(addr,str):locations.append(addr);continue
            parts=[]
            for key in ('addressLocality','addressRegion','addressCountry'):
                value=addr.get(key)
                if isinstance(value,dict):value=value.get('name','')
                if value:parts.append(str(value))
            if parts:locations.append(', '.join(parts))
        eligibility=node.get('applicantLocationRequirements') or []
        for region in (eligibility if isinstance(eligibility,list) else [eligibility]):
            if isinstance(region,dict) and region.get('name'):locations.append('Applicants: '+str(region['name']))
        location=' · '.join(dict.fromkeys(locations))
        if node.get('jobLocationType')=='TELECOMMUTE': location='Remote'+(' · '+location if location else '')
        job.update(title=plain(node.get('title','')),company=org.get('name',''),description=plain(node.get('description','')),
                   location=location,posted_at=node.get('datePosted'),**salary_from_json(node.get('baseSalary')))
        if employer_page(url) and job['company'] and (number:=requisition(node)):
            job['requisition']=number
        sources={'title':'title','company':'hiringOrganization','description':'description','location':'jobLocation',
                 'posted_at':'datePosted','requisition':'identifier','salary_min':'baseSalary','salary_max':'baseSalary'}
        job['provenance']={k:'jsonld.'+field for k,field in sources.items() if job.get(k)}
    else:
        title=soup.find('h1') or soup.find('title')
        main=soup.find('main') or soup.body or soup
        description=plain(str(main))[:45000]
        if len(description)<100: raise ValueError('This page needs a browser or sign-in. Paste the job description instead.')
        job.update(title=plain(str(title))[:200] if title else 'Imported role',company='',description=description,
                   provenance={'description':'html.text'})
        if title:job['provenance']['title']='html.'+title.name
    if employer_page(url):
        job['apply_url']=application_url(soup,document_url or url,job.get('requisition',''))
        if job['apply_url']:job['provenance']['apply_url']='html.apply_link'
    return job


def _published(value):
    """Normalize explicit publisher dates. Edits and internal creation dates aren't publication."""
    if not value or isinstance(value,bool):return None
    try:
        if isinstance(value,(float,int)) or (isinstance(value,str) and value.isdigit()):
            stamp=float(value)
            return datetime.fromtimestamp(stamp/1000 if stamp>=10**12 else stamp,timezone.utc).isoformat()
        if isinstance(value,str):
            try:return datetime.fromisoformat(value).isoformat()
            except ValueError:return parsedate_to_datetime(value).isoformat()
    except (TypeError,ValueError,OverflowError,OSError):
        return None


def _parse_feed(source,response):
    kind=source['kind']; locator=source['locator']; company=source['name']
    # Retain all ATS IDs for disappearance checks. Only scans can omit unused HTML.
    def needs_detail(title):
        return not source.get('_scan') or title_candidate(title)
    results=[]
    if kind=='greenhouse':
        data=response.json()
        for j in data.get('jobs',[]):
            # Use the same employer's public ATS form instead of a marketing
            # wrapper that may hide it behind a separate security checkpoint.
            apply=f'https://job-boards.greenhouse.io/embed/job_app?for={locator}&token={j["id"]}'
            results.append({'title':j['title'],'company':company,'posted_at':_published(j.get('first_published') or j.get('published_at')),'description':plain(j.get('content','')) if needs_detail(j['title']) else '','url':j['absolute_url'],'apply_url':apply,'location':j.get('location',{}).get('name',''),'external_key':f"greenhouse:{j['id']}"})
    elif kind in ('lever','lever_eu'):
        data=response.json()
        for j in data:
            cat=j.get('categories',{})
            salary=j.get('salaryRange') or {}
            description=(j.get('descriptionPlain','')+'\n'+'\n'.join(x.get('text','')+' '+plain(x.get('content','')) for x in j.get('lists',[]))+'\n'+j.get('additionalPlain','')) if needs_detail(j['text']) else ''
            results.append({'title':j['text'],'posted_at':_published(j.get('publishedAt') or j.get('postedAt')),'company':company,'description':description,'url':j['hostedUrl'],'apply_url':j['applyUrl'],'location':cat.get('location','')+' '+j.get('workplaceType',''),'external_key':f"lever:{j['id']}",'salary_min':salary.get('min'),'salary_max':salary.get('max'),'currency':(salary.get('currency') or '') if salary else 'USD','salary_period':(salary.get('interval') or '') if salary else 'year'})
    elif kind=='ashby':
        data=response.json()
        for j in data.get('jobs',[]):
            if j.get('isListed') is False: continue
            # Ashby's isRemote is also true for hybrid roles. Its explicit
            # workplaceType is the reliable distinction for a remote-only search.
            workplace={'Remote':'Remote','Hybrid':'Hybrid','OnSite':'On-site'}.get(j.get('workplaceType'),'Remote or hybrid' if j.get('isRemote') else '')
            locations=[j.get('location','')]
            addresses=[(j.get('address') or {}).get('postalAddress',{})]
            for secondary in j.get('secondaryLocations') or []:
                locations.append(secondary.get('location',''))
                addresses.append(secondary.get('address') or {})
            locations.extend(a.get('addressCountry','') for a in addresses)
            location=' · '.join(dict.fromkeys(x for x in [workplace,*locations] if x))
            employment=j.get('employmentType','')
            description=j.get('descriptionPlain') or plain(j.get('descriptionHtml',''))
            compensation=j.get('compensation') or {}
            description+='\nEmployment: '+employment+'\nPublished compensation: '+str(compensation.get('compensationTierSummary') or compensation.get('scrapeableCompensationSalarySummary') or 'Not specified')
            results.append({'title':j['title'],'company':company,'description':description,'url':j['jobUrl'],'apply_url':j['applyUrl'],'location':location,'employment_type':employment,'external_key':'ashby:'+j['jobUrl'].rstrip('/').split('/')[-1],'posted_at':j.get('publishedAt')})
    elif kind=='remotive':
        data=response.json()
        for j in data.get('jobs',[]):
            results.append({'title':j['title'],'company':j['company_name'],'description':plain(j['description'])+'\nSalary: '+j.get('salary',''),'url':j['url'],'apply_url':j['url'],'location':'Remote · '+j.get('candidate_required_location',''),'external_key':'remotive:'+str(j['id']),'posted_at':j.get('publication_date')})
    elif kind=='rss':
        data=ET.fromstring(response.content)
        for j in data.findall('.//item'):
            url=j.findtext('link','')
            if not url: continue
            results.append({'title':j.findtext('title',''),'posted_at':_published(j.findtext('pubDate')),'company':'','description':plain(j.findtext('description','')),'url':url,'apply_url':url,'location':'','external_key':job_key(url)})
    return results


def _careers_links(final,html):
    links={}
    for a in BeautifulSoup(html,'html.parser').select('a[href]'):
        target=urljoin(final,a['href'])
        if not re.search(r'/jobs?/|/careers?/[^/]+|/positions?/',target):continue
        title=a.get_text(' ',strip=True)
        if len(title)>5:links[target]=links.get(target,False) or title_candidate(title)
    return sorted(links,key=links.get,reverse=True)


def detail_window(source,links,limit):
    """Keep the leading listings and rotate the tail rather than reading the same prefix forever."""
    if 'validation_limit' in source:return links[:source['validation_limit']]
    if store:=source.get('_store'):
        from .job_import import existing_job
        with store.read_snapshot():
            fresh=[]
            for url in links:
                try:
                    if not existing_job(store,canonical_url(url)):fresh.append(url)
                    else:source['_known']=source.get('_known',0)+1
                except ValueError:source['_partial']=True
        links=fresh
    if len(links)>limit:source['_partial']=True
    if len(links)<2:return links
    # Revisit a small fresh prefix. If time runs short, advance only by the number
    # actually attempted so slow boards cannot permanently starve the tail.
    head=min(4,len(links)//4)
    tail=links[head:]
    start=source.get('_cursor',0)%len(tail)
    source['_window']=(start,head,len(tail))
    return links[:head]+(tail[start:]+tail[:start])[:limit-head]


def advance_window(source,attempted):
    if window:=source.pop('_window',None):
        start,head,size=window
        source['_cursor']=(start+max(0,attempted-head))%size


async def fetch_source(source):
    kind=source['kind']; locator=source['locator']; company=source['name']
    results=[]
    if kind=='generated':
        from .generated_readers import fetch_jobs
        results=await fetch_jobs(source)
    elif kind in ('greenhouse','lever','lever_eu','ashby','remotive','rss'):
        if kind=='greenhouse':
            response=await fetch(f'https://boards-api.greenhouse.io/v1/boards/{locator}/jobs?content=true',max_bytes=32_000_000)
        elif kind in ('lever','lever_eu'):
            host='api.eu.lever.co' if kind=='lever_eu' else 'api.lever.co'
            response=await fetch(f'https://{host}/v0/postings/{locator}?mode=json')
        elif kind=='ashby':
            response=await fetch(f'https://api.ashbyhq.com/posting-api/job-board/{locator}?includeCompensation=true')
        elif kind=='remotive':
            response=await fetch('https://remotive.com/api/remote-jobs?category=software-dev')
        else:
            response=await fetch(locator,accept='application/xml,text/xml')
        async with source.get('_cpu') or nullcontext():
            results=await asyncio.to_thread(_parse_feed,source,response)
    elif kind=='careers':
        from . import saic, venturefizz, regional_boards
        if regional_boards.board(locator):
            results=await regional_boards.fetch_jobs(locator,source)
            for j in results:j['source']=kind+':'+locator
            return results
        if venturefizz.is_board(locator):
            results=await venturefizz.fetch_jobs(source)
            for j in results:j['source']=kind+':'+locator
            return results
        if saic.is_board(locator):
            results=await saic.fetch_jobs()
            for j in results:j['source']=kind+':'+locator
            return results
        from .public_reader import read
        deadline=asyncio.get_running_loop().time()+65
        final,html=await read(locator,require_links=True)
        links=await asyncio.to_thread(_careers_links,final,html)
        urls=await asyncio.to_thread(detail_window,source,links,60)
        attempted=0
        for url in urls:
            if asyncio.get_running_loop().time()>deadline:
                source['_partial']=True
                break
            try:
                attempted+=1
                detail_url,detail_html=await asyncio.wait_for(read(url),15)
                j=await asyncio.to_thread(parse_job_page,detail_url,detail_html)
                if not j.get('company') and (not title_candidate(j.get('title','')) or len(j.get('description',''))<200):continue
                if not j.get('company'): j['company']=company
                results.append(j)
            except Exception:
                source['_partial']=True
            await asyncio.sleep(.3)
        advance_window(source,attempted)
    else: raise ValueError('Unsupported source type')
    source_locator=json.loads(locator)['board'] if kind=='generated' else locator
    for j in results: j['source']=kind+':'+source_locator
    return results


def _screen(jobs,profile,daily):
    from .roles import plausible
    from .saic_review import belongs
    from .regional_boards import unresolved_builtin
    counts=dict(listings=len(jobs),excluded_title=0,excluded_rules=0,outside_roles=0,dedicated=0,unresolved=0)
    accepted=[]
    for job in jobs:
        if not title_candidate(job['title']):counts['excluded_title']+=1
        elif belongs(job):counts['dedicated']+=1
        elif daily and unresolved_builtin(job):counts['unresolved']+=1
        elif hard_exclusion(job,profile):counts['excluded_rules']+=1
        elif daily and not plausible(job):counts['outside_roles']+=1
        else:accepted.append((job,evaluation_priority(job)))
    return accepted,counts


async def scan(store):
    from .company_boards import paused
    from .saic_review import dedicated
    daily=store.get('daily_sessions')
    batch=store.one("SELECT id FROM daily_batch WHERE state='searching'") if daily else None
    if daily and not batch:return 0
    if paused(store):
        if batch:raise ScanPaused
        return 0
    if now()-store.get('source_expansion_at',0)>=7*86400:
        await expand_sources(store)
    profile=store.get('profile',{})
    sources=[s for s in store.rows('SELECT * FROM source WHERE enabled=1 ORDER BY last_checked ASC') if not dedicated(s)]
    totals=dict(batch=batch and batch['id'],sources=len(sources),checked=0,partial=0,errors=0,
                listings=0,excluded_title=0,excluded_rules=0,outside_roles=0,dedicated=0,unresolved=0,
                duplicates=0,known_links=0,candidates=0)
    checkpoint=store.get('scan_progress') if batch else None
    completed=set()
    if checkpoint and checkpoint['totals']['batch']==batch['id']:
        completed.update(checkpoint['completed'])
        totals.update(checkpoint['totals'],sources=len(sources))
    interrupted=False
    # Four in-flight downloads, one CPU-heavy Python parser. Competing parser threads
    # otherwise starve the event loop and make even a small dashboard query stall.
    cpu=asyncio.Lock()
    queue=iter(sources)
    loop=asyncio.get_running_loop()

    def active(source):
        nonlocal interrupted
        with store.read_snapshot():
            if interrupted or paused(store):
                interrupted=True
                return False
            return ((not batch or store.one("SELECT 1 FROM daily_batch WHERE id=? AND state='searching'",(batch['id'],))) and
                    store.one('SELECT 1 FROM source WHERE id=? AND enabled=1 AND kind=? AND locator=?',
                              (source['id'],source['kind'],source['locator'])))

    async def scan_next():
        for source in queue:
            if interrupted:break
            if source['id'] in completed or not await asyncio.to_thread(active,source):continue
            try:
                if source['kind']=='generated':
                    from .generated_readers import stopped
                    if stopped(store,source):continue
                request=dict(source,_scan=True,_cpu=cpu)
                if source['kind'] in ('generated','careers'):
                    cursor='discovery_cursor:'+source['id']
                    previous=store.get(cursor,0)
                    request.update(_cursor=previous,_store=store)
                try:
                    jobs=await asyncio.wait_for(fetch_source(request),90)
                except httpx.HTTPStatusError as error:
                    from . import company_boards,regional_boards,venturefizz,saic
                    status=error.response.status_code
                    locator=source['locator']
                    employer=source['kind'] in ('ashby','greenhouse','lever','lever_eu')
                    if source['kind']=='careers':
                        employer=not (regional_boards.board(locator) or venturefizz.is_board(locator)
                                      or saic.is_board(locator) or company_boards.aggregate(locator))
                    if source['kind']=='generated':
                        employer=str(error.request.url)==json.loads(locator)['board']
                    if employer and status in (404,410) and await company_boards.replace_missing(store,source,status):
                        completed.add(source['id'])
                        continue
                    raise
                async with cpu:
                    candidates,counts=await asyncio.to_thread(_screen,jobs,profile,daily)
                    if not active(source):continue
                    until=loop.time()+0.012
                    for j,priority in candidates:
                        if loop.time()>=until:
                            await asyncio.sleep(0)
                            if not active(source):break
                            until=loop.time()+0.012
                        j['status']='discovered'
                        job_id,new=store.upsert_job(j)
                        if new:
                            store.enqueue('evaluate',job_id,priority=priority)
                            totals['candidates']+=1
                        else:totals['duplicates']+=1
                    if source['kind'] in ('greenhouse','lever','lever_eu','ashby'):
                        if not active(source):continue
                        present={j['external_key'] for j in jobs}
                        for old in store.rows("SELECT id,external_key FROM job WHERE source=? AND archived=0 AND submission_state='none' AND status IN ('discovered','review','matched','queued','needs_you')",(source['kind']+':'+source['locator'],)):
                            if loop.time()>=until:
                                await asyncio.sleep(0)
                                if not active(source):break
                                until=loop.time()+0.012
                            if old['external_key'] in present: continue
                            from .posting_health import flag
                            flag(store,old['id'])
                    if not active(source):continue
                    for key,n in counts.items():totals[key]+=n
                    totals['known_links']+=request.get('_known',0)
                    totals['partial']+=int(request.get('_partial',False))
                    if '_cursor' in request and request['_cursor']!=previous:
                        store.set(cursor,request['_cursor'])
                    store.execute('UPDATE source SET last_checked=?,last_error=NULL,count=? WHERE id=?',
                                  (now(),len(jobs)+request.get('_known',0),source['id']))
                    totals['checked']+=1
            except Exception as e:
                totals['errors']+=1
                if not active(source):continue
                if source['kind']=='generated':
                    from .generated_readers import maintain
                    controls={k:store.get(k) for k in ('preferences','application_drain')}
                    try:
                        board=json.loads(source['locator'])['board']
                        await maintain(store,source['name'],board,controls=controls,source_id=source['id'])
                    except Exception as repair:
                        store.event('source_repair','Reader repair failed',details={'id':source['id'],'error':type(repair).__name__})
                label=f'HTTP {e.response.status_code}' if isinstance(e,httpx.HTTPStatusError) else type(e).__name__
                store.execute('UPDATE source SET last_checked=?,last_error=? WHERE id=? AND enabled=1 AND kind=? AND locator=?',
                              (now(),f'{label}: source unavailable; retry next scan',source['id'],source['kind'],source['locator']))
            completed.add(source['id'])
            await asyncio.sleep(.2)
    await asyncio.gather(*(scan_next() for _ in range(4)))
    from . import early_discovery
    prefs=store.get('preferences',{})
    for enabled,name,action in [(prefs.get('hn_enabled',False),'hn',early_discovery.hiring_comments),(prefs.get('sec_enabled',False),'sec',early_discovery.funding_leads)]:
        if enabled and not interrupted and not paused(store):
            try: await action(store);store.set(name+'_discovery_error',None)
            except Exception as e:store.set(name+'_discovery_error',type(e).__name__+': early discovery unavailable; will retry next scan.')
    if batch and (interrupted or paused(store)):
        store.set('scan_progress',dict(totals=totals,completed=sorted(completed)))
        raise ScanPaused
    if checkpoint:store.set('scan_progress',None)
    count=totals['candidates']
    store.event('scan',f'Discovery added {count} new roles',details=totals)
    return count


async def watchlist_candidates(store):
    entries=json.loads((Path(__file__).parent/'company_watchlist.json').read_text())
    candidates=[];statuses=[];semaphore=asyncio.Semaphore(4)
    async def inspect(item):
        async with semaphore:
            name,url=item['name'],item['url'];found=[]
            try:
                kind,locator=source_from_url(url)
                if kind!='careers':found=[{'kind':kind,'locator':locator,'name':name}]
                else:
                    response=await asyncio.wait_for(fetch(url,accept='text/html'),20)
                    for target in re.findall(r'https://(?:job-boards\.greenhouse\.io|boards\.greenhouse\.io|jobs\.(?:eu\.)?lever\.co|jobs\.ashbyhq\.com)/[A-Za-z0-9_-]+',response.text):
                        k,l=source_from_url(target)
                        if l!='embed':found.append({'kind':k,'locator':l,'name':name})
                    if not found:found=[{'kind':'careers','locator':url,'name':name}]
                candidates.extend(found)
                statuses.append({**item,'state':'No validated engineering feed yet','candidates':found,'checked_at':now()})
            except Exception:statuses.append({**item,'state':'Website unavailable; retry next week','checked_at':now()})
    await asyncio.gather(*(inspect(item) for item in entries))
    store.set('company_watchlist',statuses)
    return candidates


async def expand_sources(store):
    """Weekly, bounded discovery of public ATS boards; no model or paid search.

    Links are candidates only. Every new board must respond with real engineering
    postings before it is enabled. Existing disabled sources remain disabled.
    """
    candidates={}
    for item in await watchlist_candidates(store):
        candidates.setdefault((item['kind'],item['locator'].lower()),item)
    def collect(text,company=''):
        text=unescape(text or '')
        for url in re.findall(r'https://(?:job-boards\.greenhouse\.io|boards\.greenhouse\.io|jobs\.(?:eu\.)?lever\.co|jobs\.ashbyhq\.com)/[A-Za-z0-9_-]+(?:/[^\s<>"\)]*)?',text or ''):
            kind,locator=source_from_url(url)
            if locator.lower()=='embed':continue
            if not re.fullmatch(r'[A-Za-z0-9_-]{1,80}',locator):continue
            candidates.setdefault((kind,locator.lower()),{'kind':kind,'locator':locator,'name':company or locator.replace('-',' ').title()})
    for row in store.rows('SELECT company,url,apply_url FROM job ORDER BY created_at DESC LIMIT 1500'):
        collect(row['url'],row['company']);collect(row['apply_url'],row['company'])
    for i,row in enumerate(store.rows('SELECT body FROM message ORDER BY received_at DESC LIMIT 100')):
        collect(row['body'])
        if i%5==0:await asyncio.sleep(0)
    # Hiring threads provide fresh employer links without guessing board names.
    try:
        result=(await fetch('https://hn.algolia.com/api/v1/search_by_date?tags=story,author_whoishiring&query=Who%20is%20hiring&hitsPerPage=3')).json()
        hit=next((h for h in result.get('hits',[]) if re.match(r'^Ask HN: Who is hiring\?',h.get('title',''),re.I)),None)
        if hit:
            thread=(await fetch('https://hn.algolia.com/api/v1/items/'+str(int(hit['objectID'])),max_bytes=16_000_000)).json()
            stack=[thread];visited=0
            while stack and visited<2000:
                node=stack.pop();visited+=1
                if visited%25==0:await asyncio.sleep(0)
                collect(node.get('text',''));stack.extend(node.get('children') or [])
        store.set('source_expansion_error',None)
    except Exception:
        store.set('source_expansion_error','The public hiring index was unavailable; saved job and email links were still checked.')
    existing={(s['kind'],s['locator'].lower()) for s in store.rows('SELECT kind,locator FROM source')}
    retired=store.get('retired_boards',{})
    checked_at=store.get('source_candidates_checked',{})
    checked_at={key:stamp for key,stamp in checked_at.items() if now()-stamp<7*86400}
    added=0;checked=0;pending=[];validation_limit=asyncio.Semaphore(4);cpu=asyncio.Lock()
    for key,source in candidates.items():
        if key in existing:continue
        checked_key=':'.join(key)
        if checked_key in retired or checked_key in checked_at:continue
        if checked>=25:break
        checked+=1
        checked_at[checked_key]=now()
        pending.append((key,source))
    async def validate(key,source):
        nonlocal added
        try:
            async with validation_limit:
                jobs=await asyncio.wait_for(fetch_source(dict(source,_cpu=cpu,_scan=True,validation_limit=8)),35)
            if not any(title_candidate(j['title']) for j in jobs):return
            with store.connect(True) as con:
                if con.execute('SELECT 1 FROM source WHERE kind=? AND lower(locator)=lower(?)',(source['kind'],source['locator'])).fetchone():return
                con.execute('INSERT INTO source(id,kind,name,locator,enabled,last_checked,count) VALUES(?,?,?,?,1,?,?)',(uid(),source['kind'],source['name'],source['locator'],now(),len(jobs)))
            added+=1;existing.add(key)
        except Exception:return
    await asyncio.gather(*(validate(*item) for item in pending))
    store.set('source_expansion_at',now())
    store.set('source_candidates_checked',checked_at)
    statuses=store.get('company_watchlist',[])
    sources={(s['kind'],s['locator'].lower()):s for s in store.rows('SELECT kind,locator,enabled FROM source')}
    for item in statuses:
        matched=[sources.get((c['kind'],c['locator'].lower())) for c in item.pop('candidates',[])]
        if not any(matched):
            matched=store.rows('SELECT enabled FROM source WHERE lower(name)=lower(?)',(item['name'],))
        if any(s and s['enabled'] for s in matched):item['state']='Validated source enabled'
        elif any(matched):item['state']='Source exists; disabled by your settings'
    store.set('company_watchlist',sorted(statuses,key=lambda x:x['name'].casefold()))
    store.event('source_expansion',f'Weekly discovery validated {checked} new boards and enabled {added}.')
    return added


SEED_SOURCES=[(s['kind'],s['name'],s['locator']) for s in json.loads(
    Path(__file__).with_name('discovery_sources.json').read_text()
)]
SOURCE_CATALOG_VERSION=2


def seed_sources(store):
    if store.get('source_catalog_version',0)>=SOURCE_CATALOG_VERSION: return
    with store.connect(True) as con:
        for kind,name,locator in SEED_SOURCES:
            existing=con.execute('SELECT id FROM source WHERE kind=? AND lower(locator)=lower(?)',(kind,locator)).fetchone()
            if not existing:
                con.execute('INSERT INTO source(id,kind,name,locator) VALUES(?,?,?,?)',(uid(),kind,name,locator))
        # Ramp moved its active postings to Ashby; the old board contains a
        # single obsolete legal listing. Retain its record for history.
        con.execute("UPDATE source SET enabled=0 WHERE kind='greenhouse' AND locator='ramp'")
    store.set('sources_seeded',True)
    store.set('source_catalog_version',SOURCE_CATALOG_VERSION)

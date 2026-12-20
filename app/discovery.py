from __future__ import annotations

import asyncio
import json
import re
import httpx
from html import unescape
from pathlib import Path
from urllib.parse import urlsplit, urljoin, parse_qs
from xml.etree import ElementTree as ET

from bs4 import BeautifulSoup

from .net import canonical_url, fetch, plain
from .store import now, uid
from .matching import hard_exclusion, evaluation_priority
from .roles import title_candidate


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
    if 'greenhouse.io' in (p.hostname or '') and match: return 'greenhouse:'+match[1]
    if p.hostname and p.hostname.endswith('ashbyhq.com'):
        return 'ashby:'+p.path.rstrip('/').removesuffix('/application').split('/')[-1]
    if p.hostname and 'lever.co' in p.hostname:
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
    response=await fetch(url,accept='text/html')
    return parse_job_page(url,response.text)


def parse_job_page(url,html):
    soup=BeautifulSoup(html,'html.parser')
    candidates=[]
    for script in soup.select('script[type="application/ld+json"]'):
        try: data=json.loads(script.string or script.text)
        except ValueError: continue
        stack=data if isinstance(data,list) else [data]
        while stack:
            node=stack.pop()
            if not isinstance(node,dict): continue
            stack.extend(node.get('@graph',[]))
            if node.get('@type')=='JobPosting' or 'JobPosting' in (node.get('@type') or []): candidates.append(node)
    if candidates:
        node=candidates[0]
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
        return {'title':plain(node.get('title','')),'company':org.get('name',''),'description':plain(node.get('description','')),'url':url,'apply_url':url,'external_key':job_key(url),'source':'link','location':location,'posted_at':node.get('datePosted'),**salary_from_json(node.get('baseSalary'))}
    title=soup.find('h1') or soup.find('title')
    main=soup.find('main') or soup.body or soup
    description=plain(str(main))[:45000]
    if len(description)<100: raise ValueError('This page needs a browser or sign-in. Paste the job description instead.')
    return {'title':plain(str(title))[:200] if title else 'Imported role','company':'','url':url,'apply_url':url,'description':description,'external_key':job_key(url),'source':'link'}


async def fetch_source(source):
    kind=source['kind']; locator=source['locator']; company=source['name']
    results=[]
    if kind=='generated':
        from .generated_readers import fetch_jobs
        results=await fetch_jobs(source)
    elif kind=='greenhouse':
        data=(await fetch(f'https://boards-api.greenhouse.io/v1/boards/{locator}/jobs?content=true',max_bytes=32_000_000)).json()
        for j in data.get('jobs',[]):
            # Use the same employer's public ATS form instead of a marketing
            # wrapper that may hide it behind a separate security checkpoint.
            apply=f'https://job-boards.greenhouse.io/embed/job_app?for={locator}&token={j["id"]}'
            results.append({'title':j['title'],'company':company,'description':plain(j.get('content','')),'url':j['absolute_url'],'apply_url':apply,'location':j.get('location',{}).get('name',''),'external_key':f"greenhouse:{j['id']}"})
    elif kind in ('lever','lever_eu'):
        host='api.eu.lever.co' if kind=='lever_eu' else 'api.lever.co'
        data=(await fetch(f'https://{host}/v0/postings/{locator}?mode=json')).json()
        for j in data:
            cat=j.get('categories',{})
            salary=j.get('salaryRange') or {}
            description=j.get('descriptionPlain','')+'\n'+'\n'.join(x.get('text','')+' '+plain(x.get('content','')) for x in j.get('lists',[]))+'\n'+j.get('additionalPlain','')
            results.append({'title':j['text'],'company':company,'description':description,'url':j['hostedUrl'],'apply_url':j['applyUrl'],'location':cat.get('location','')+' '+j.get('workplaceType',''),'external_key':f"lever:{j['id']}",'salary_min':salary.get('min'),'salary_max':salary.get('max'),'currency':(salary.get('currency') or '') if salary else 'USD','salary_period':(salary.get('interval') or '') if salary else 'year'})
    elif kind=='ashby':
        data=(await fetch(f'https://api.ashbyhq.com/posting-api/job-board/{locator}?includeCompensation=true')).json()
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
        data=(await fetch('https://remotive.com/api/remote-jobs?category=software-dev')).json()
        for j in data.get('jobs',[]):
            results.append({'title':j['title'],'company':j['company_name'],'description':plain(j['description'])+'\nSalary: '+j.get('salary',''),'url':j['url'],'apply_url':j['url'],'location':'Remote · '+j.get('candidate_required_location',''),'external_key':'remotive:'+str(j['id']),'posted_at':j.get('publication_date')})
    elif kind=='rss':
        data=ET.fromstring((await fetch(locator,accept='application/xml,text/xml')).content)
        for j in data.findall('.//item')[:150]:
            url=j.findtext('link','')
            if not url: continue
            results.append({'title':j.findtext('title',''),'company':'','description':plain(j.findtext('description','')),'url':url,'apply_url':url,'location':'','external_key':job_key(url)})
    elif kind=='careers':
        from . import saic, venturefizz, regional_boards
        if regional_boards.board(locator):
            results=await regional_boards.fetch_jobs(locator)
            for j in results:j['source']=kind+':'+locator
            return results
        if venturefizz.is_board(locator):
            results=await venturefizz.fetch_jobs()
            for j in results:j['source']=kind+':'+locator
            return results
        if saic.is_board(locator):
            results=await saic.fetch_jobs()
            for j in results:j['source']=kind+':'+locator
            return results
        from .public_reader import read
        final,html=await read(locator,require_links=True)
        soup=BeautifulSoup(html,'html.parser')
        links=[]
        for a in soup.select('a[href]'):
            target=urljoin(final,a['href'])
            if re.search(r'/jobs?/|/careers?/[^/]+|/positions?/',target) and len(a.get_text(strip=True))>5:
                links.append(target)
        deadline=asyncio.get_running_loop().time()+65
        for url in list(dict.fromkeys(links))[:source.get('validation_limit',40)]:
            if asyncio.get_running_loop().time()>deadline:break
            try:
                detail_url,detail_html=await asyncio.wait_for(read(url),15)
                j=parse_job_page(detail_url,detail_html)
                if not j.get('company') and (not title_candidate(j.get('title','')) or len(j.get('description',''))<200):continue
                if not j.get('company'): j['company']=company
                results.append(j)
            except (ValueError,Exception): continue
            await asyncio.sleep(.3)
    else: raise ValueError('Unsupported source type')
    source_locator=json.loads(locator)['board'] if kind=='generated' else locator
    for j in results: j['source']=kind+':'+source_locator
    return results


async def scan(store):
    if not store.get('preferences',{}).get('paused',True) and now()-store.get('source_expansion_at',0)>=7*86400:
        await expand_sources(store)
    count=0
    profile=store.get('profile',{})
    daily=store.get('daily_sessions')
    from .roles import plausible
    from .saic_review import dedicated
    sources=iter(store.rows('SELECT * FROM source WHERE enabled=1 ORDER BY last_checked ASC'))
    async def scan_next():
        nonlocal count
        for source in sources:
            if dedicated(source):continue
            if store.get('preferences',{}).get('paused',True): break
            try:
                if source['kind']=='generated':
                    from .generated_readers import stopped
                    if stopped(store,source):continue
                try:
                    jobs=await asyncio.wait_for(fetch_source(source),90)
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
                        continue
                    raise
                if store.get('preferences',{}).get('paused',True): break
                added=0
                for j in jobs:
                    if not title_candidate(j['title']) or hard_exclusion(j,profile): continue
                    if daily and not plausible(j):continue
                    j['status']='discovered'
                    job_id,new=store.upsert_job(j)
                    if new:
                        store.enqueue('evaluate',job_id,priority=evaluation_priority(j))
                        added+=1
                count+=added
                if source['kind'] in ('greenhouse','lever','lever_eu','ashby'):
                    present={j['external_key'] for j in jobs}
                    for old in store.rows("SELECT id,external_key,fit FROM job WHERE source=? AND archived=0 AND submission_state='none' AND status IN ('discovered','review','matched','queued','needs_you')",(source['kind']+':'+source['locator'],)):
                        fit=json.loads(old['fit'])
                        if old['external_key'] in present: continue
                        from .posting_health import flag
                        flag(store,old['id'])
                store.execute('UPDATE source SET last_checked=?,last_error=NULL,count=? WHERE id=?',(now(),len(jobs),source['id']))
            except Exception as e:
                if source['kind']=='generated':
                    from .generated_readers import maintain
                    controls={k:store.get(k) for k in ('preferences','application_drain')}
                    await maintain(store,source['name'],json.loads(source['locator'])['board'],controls=controls,source_id=source['id'])
                label=f'HTTP {e.response.status_code}' if isinstance(e,httpx.HTTPStatusError) else type(e).__name__
                store.execute('UPDATE source SET last_checked=?,last_error=? WHERE id=? AND enabled=1 AND kind=? AND locator=?',
                              (now(),f'{label}: source unavailable; retry next scan',source['id'],source['kind'],source['locator']))
            await asyncio.sleep(.2)
    await asyncio.gather(*(scan_next() for _ in range(4)))
    from . import early_discovery
    prefs=store.get('preferences',{})
    for enabled,name,action in [(prefs.get('hn_enabled',False),'hn',early_discovery.hiring_comments),(prefs.get('sec_enabled',False),'sec',early_discovery.funding_leads)]:
        if enabled and not store.get('preferences',{}).get('paused',True):
            try: await action(store);store.set(name+'_discovery_error',None)
            except Exception as e:store.set(name+'_discovery_error',type(e).__name__+': early discovery unavailable; will retry next scan.')
    store.event('scan',f'Discovery added {count} new roles')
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
    for row in store.rows('SELECT body FROM message ORDER BY received_at DESC LIMIT 100'):collect(row['body'])
    # Hiring threads provide fresh employer links without guessing board names.
    try:
        result=(await fetch('https://hn.algolia.com/api/v1/search_by_date?tags=story,author_whoishiring&query=Who%20is%20hiring&hitsPerPage=3')).json()
        hit=next((h for h in result.get('hits',[]) if re.match(r'^Ask HN: Who is hiring\?',h.get('title',''),re.I)),None)
        if hit:
            thread=(await fetch('https://hn.algolia.com/api/v1/items/'+str(int(hit['objectID'])),max_bytes=16_000_000)).json()
            stack=[thread];visited=0
            while stack and visited<2000:
                node=stack.pop();visited+=1
                collect(node.get('text',''));stack.extend(node.get('children') or [])
        store.set('source_expansion_error',None)
    except Exception:
        store.set('source_expansion_error','The public hiring index was unavailable; saved job and email links were still checked.')
    existing={(s['kind'],s['locator'].lower()) for s in store.rows('SELECT kind,locator FROM source')}
    retired=store.get('retired_boards',{})
    checked_at=store.get('source_candidates_checked',{})
    checked_at={key:stamp for key,stamp in checked_at.items() if now()-stamp<7*86400}
    added=0;checked=0;pending=[];validation_limit=asyncio.Semaphore(4)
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
            async with validation_limit:jobs=await asyncio.wait_for(fetch_source(source),35)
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

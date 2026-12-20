"""Public regional boards, retaining the hiring employer and original evidence."""
import asyncio
import re
from urllib.parse import urlsplit,urljoin,parse_qs
import httpx
from bs4 import BeautifulSoup
from .net import canonical_url,fetch,plain
from .roles import title_candidate
from .public_reader import read


def is_builtin(url):
    host=(urlsplit(url).hostname or '').rstrip('.')
    return host=='builtin.com' or host.endswith('.builtin.com')


def unresolved_builtin(job):
    route=job.get('apply_url') or ''
    return is_builtin(route) or (not route and is_builtin(job.get('url') or ''))


async def builtin_destination(job):
    """Only a same-listing ApplyRedirect may resolve a Built In link to an employer."""
    route=job.get('apply_url') or ''
    if not route:return ''
    if is_builtin(route):
        link=urlsplit(route)
        if (link.scheme!='https' or not link.path.startswith('/job/') or
            link.path.rstrip('/')!=urlsplit(job['url']).path.rstrip('/') or
            parse_qs(link.query).get('handler')!=['ApplyRedirect']):return ''
        try:
            response=await asyncio.wait_for(fetch(route,accept='text/html'),10)
            route=canonical_url(str(response.url))
        except (ValueError,httpx.HTTPError,TimeoutError):
            return ''
    dest=urlsplit(route)
    if dest.scheme!='https' or not dest.hostname or is_builtin(route):return ''
    if 'ApplyRedirect' in parse_qs(dest.query).get('handler',[]):return ''
    if re.search(r'/(?:login|sign-in|signin|register|search)(?:/|$)',dest.path,re.I):return ''
    if not (re.search(r'/[^/]*[0-9][^/]*|/(?:jobs?|positions?|openings?)/[^/]+',dest.path,re.I)
            or re.search(r'(?:^|&)(?:gh_jid|job_?id|req_?id)=[a-z0-9-]+',dest.query,re.I)):return ''
    return route


async def builtin_posting(url,html):
    from .discovery import job_key
    job=await asyncio.to_thread(parse,url,html)
    job['apply_url']=await builtin_destination(job)
    if job['apply_url']:job['external_key']=job_key(job['apply_url'])
    return job


def board(url):
    p=urlsplit(url)
    if p.hostname in ('myhatchpad.com','www.myhatchpad.com') and p.path.rstrip('/')=='/jobs':return 'hatchpad'
    if p.hostname in ('builtin.com','www.builtin.com') and p.path.rstrip('/')=='/jobs/washington-dc':return 'builtin'


def links(url,html):
    soup=BeautifulSoup(html,'html.parser');result={}
    for a in soup.select('a[href]'):
        raw=urljoin(url,a['href'])
        if urlsplit(raw).scheme not in ('http','https'):continue
        target=canonical_url(raw)
        if urlsplit(target).hostname!=urlsplit(url).hostname or not urlsplit(target).path.startswith('/job/'):continue
        if not title_candidate(a.get_text(' ',strip=True)):continue
        result[target]=None
    return list(result)


def parse(url,html):
    from .discovery import parse_job_page,job_key
    soup=BeautifulSoup(html,'html.parser')
    if 'myhatchpad.com' in urlsplit(url).hostname:
        title=soup.select_one('h1.entry-title');company=soup.select_one('.job-page-quick-hits h2');apply=soup.select_one('a[href*="jobs.lever.co/"]')
        # Preserve requirements and location, not only the first description block.
        blocks=[plain(str(n)) for n in soup.select('.et_pb_text_inner') if not n.select('form')]
        if not title or not company or not apply:raise ValueError('Incomplete Hatchpad posting')
        description='\n\n'.join(dict.fromkeys(blocks))
        loc=soup.select_one('.job-title-mobile')
        location=loc.get_text(' ',strip=True) if loc else ''
        for line in description.splitlines():
            if '🏢' in line or '📍' in line:location+=' '+line.strip()
        result=dict(title=title.get_text(' ',strip=True),company=company.get_text(' ',strip=True),description=description,location=location.strip(),url=url,apply_url=canonical_url(apply['href']),external_key=job_key(apply['href']))
    else:
        result=parse_job_page(url,html)
        apply=soup.find('a',href=lambda v:v and 'handler=ApplyRedirect' in v)
        if not result.get('company'):raise ValueError('Built In did not provide a structured posting')
        # Some public listings omit an application route. Preserve the posting for
        # employer-board research; never invent a destination or mark it applied.
        if apply:
            target=canonical_url(urljoin(url,apply['href']))
            if urlsplit(target).hostname==urlsplit(url).hostname:result['apply_url']=target
        # parse_job_page currently selects the first office; retain every advertised location.
        import json
        for script in soup.select('script[type="application/ld+json"]'):
            try:data=json.loads(script.get_text())
            except ValueError:continue
            for node in data.get('@graph',[]) if isinstance(data,dict) else []:
                if node.get('@type')!='JobPosting':continue
                locations=node.get('jobLocation') or []
                if isinstance(locations,dict):locations=[locations]
                result['location']=' · '.join(', '.join(str(v) for k in ('addressLocality','addressRegion','addressCountry') if (v:=(loc.get('address') or {}).get(k))) for loc in locations)
                if node.get('jobLocationType')=='TELECOMMUTE':result['location']='Remote · '+result['location']
    if len(result.get('description',''))<100:raise ValueError('Incomplete job description')
    return result


def _pages(url,html):
    soup=BeautifulSoup(html,'html.parser')
    pages={}
    for a in soup.select('a[href]'):
        if a.get_text(strip=True) not in ('2','3','4','5'):continue
        target=urljoin(url,a['href'])
        if urlsplit(target).hostname==urlsplit(url).hostname and target!=url:pages[target]=None
    return list(pages)[:4]


async def fetch_jobs(url,source=None):
    from .discovery import detail_window,advance_window
    if source is None:source={}
    deadline=asyncio.get_running_loop().time()+75
    url,html=await asyncio.wait_for(read(url),20)
    targets=await asyncio.to_thread(links,url,html)
    for next_url in await asyncio.to_thread(_pages,url,html):
        try:
            page_url,page_html=await asyncio.wait_for(read(next_url),8)
            if urlsplit(page_url).hostname!=urlsplit(url).hostname:raise ValueError('Regional board changed host')
            targets.extend(await asyncio.to_thread(links,page_url,page_html))
        except Exception:source['_partial']=True
    if not targets:raise ValueError('Regional board returned no readable matching job links')
    targets=await asyncio.to_thread(detail_window,source,list(dict.fromkeys(targets)),60)
    if not targets:return []
    sem=asyncio.Semaphore(3)
    attempted=0
    async def detail(target):
        nonlocal attempted
        async with sem:
            attempted+=1
            try:
                final,html=await asyncio.wait_for(read(target),25)
                if board(url)=='builtin':return await builtin_posting(final,html)
                return await asyncio.to_thread(parse,final,html)
            except Exception:return None
    tasks=[asyncio.create_task(detail(u)) for u in targets]
    try:
        done,pending=await asyncio.wait(tasks,timeout=max(1,deadline-asyncio.get_running_loop().time()))
        jobs=[j for task in tasks if task in done and (j:=task.result())]
    finally:
        for task in tasks:
            if not task.done():task.cancel()
        await asyncio.gather(*tasks,return_exceptions=True)
    advance_window(source,attempted)
    if len(jobs)<len(targets):source['_partial']=True
    if not jobs:raise ValueError('Regional board details unavailable; no jobs imported')
    return jobs

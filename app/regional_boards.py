"""Public regional boards, retaining the hiring employer and original evidence."""
import asyncio
from urllib.parse import urlsplit,urljoin
from bs4 import BeautifulSoup
from .net import canonical_url,fetch,plain
from .roles import title_candidate
from .public_reader import read


def board(url):
    p=urlsplit(url)
    if p.hostname in ('myhatchpad.com','www.myhatchpad.com') and p.path.rstrip('/')=='/jobs':return 'hatchpad'
    if p.hostname in ('builtin.com','www.builtin.com') and p.path.rstrip('/')=='/jobs/washington-dc':return 'builtin'


def links(url,html):
    soup=BeautifulSoup(html,'html.parser');result=[]
    for a in soup.select('a[href]'):
        raw=urljoin(url,a['href'])
        if urlsplit(raw).scheme not in ('http','https'):continue
        target=canonical_url(raw)
        if urlsplit(target).hostname!=urlsplit(url).hostname or not urlsplit(target).path.startswith('/job/'):continue
        if not title_candidate(a.get_text(' ',strip=True)):continue
        if target not in result:result.append(target)
    return result[:25]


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
        if apply:result['apply_url']=canonical_url(urljoin(url,apply['href']))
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


async def fetch_jobs(url):
    deadline=asyncio.get_running_loop().time()+75
    url,html=await asyncio.wait_for(read(url),20)
    targets=links(url,html)
    # A bounded look past the first page avoids a page of nontechnical listings
    # starving this source without crawling the entire aggregator.
    soup=BeautifulSoup(html,'html.parser')
    for a in [a for a in soup.select('a[href]') if a.get_text(strip=True) in ('2','3')][:2]:
        next_url=urljoin(url,a['href'])
        if urlsplit(next_url).hostname!=urlsplit(url).hostname:continue
        try:
            page_url,page_html=await asyncio.wait_for(read(next_url),8)
            targets=list(dict.fromkeys(targets+links(page_url,page_html)))[:25]
        except Exception:continue
    if not targets:raise ValueError('Regional board returned no readable matching job links')
    sem=asyncio.Semaphore(3)
    async def detail(target):
        async with sem:
            try:
                final,html=await asyncio.wait_for(read(target),25)
                job=parse(final,html)
                if board(url)=='builtin' and 'handler=ApplyRedirect' in job['apply_url']:
                    # This is a public redirect GET, never an application submission.
                    try:
                        response=await asyncio.wait_for(fetch(job['apply_url'],accept='text/html'),10)
                        if urlsplit(str(response.url)).hostname not in ('builtin.com','www.builtin.com'):
                            from .discovery import job_key
                            job['apply_url']=canonical_url(str(response.url));job['external_key']=job_key(job['apply_url'])
                    except Exception:pass
                return job
            except Exception:return None
    tasks=[asyncio.create_task(detail(u)) for u in targets]
    try:
        done,pending=await asyncio.wait(tasks,timeout=max(1,deadline-asyncio.get_running_loop().time()))
        jobs=[j for task in tasks if task in done and (j:=task.result())]
    finally:
        for task in tasks:
            if not task.done():task.cancel()
        await asyncio.gather(*tasks,return_exceptions=True)
    if not jobs:raise ValueError('Regional board details unavailable; no jobs imported')
    return jobs

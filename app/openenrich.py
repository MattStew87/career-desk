"""Run OpenEnrich's local reader on a matching public employer website."""
import asyncio
import json
from pathlib import Path
import re
from urllib.parse import quote, urlsplit
from xml.etree import ElementTree

import httpx

from .company_boards import aggregate
from .company_policy import company_key
from .net import fetch, free_contact_source

RUNNER=Path(__file__).resolve().parents[1]/'tools/openenrich.mjs'
HOST=re.compile(r'(?:(?:www|jobs|careers|team|about|blog)\.)?([a-z0-9-]+\.(?:(?:co|com)\.)?[a-z]{2,24})$')


def employer_domain(company,urls):
    name=company_key(company).replace(' ','')
    domains=set()
    for url in urls:
        try:
            parts=urlsplit(url)
            match=HOST.fullmatch(parts.hostname or '')
            if parts.scheme!='https' or not match or aggregate(url):continue
        except ValueError:
            continue
        domain=match[1]
        brand=domain.split('.')[0].replace('-','')
        if len(brand)>=3 and name in (brand,domain.replace('.','').replace('-','')):
            domains.add(domain)
    return domains.pop() if len(domains)==1 else None


async def resolve(store,person):
    company=person['company']
    urls=[person['url'],*(s.get('url') for s in person.get('sources',[]) if s.get('url'))]
    for job in store.rows("""SELECT url,apply_url,description FROM job JOIN job_person ON job.id=job_person.job_id
                            WHERE person_id=? AND company=? COLLATE NOCASE LIMIT 10""",(person['id'],company)):
        urls.extend([job['url'],job['apply_url']])
        for host in re.findall(r'(?:https?://|@)([\w.-]+\.[a-z]+)\b',job['description'] or '',re.I):
            urls.append('https://'+host)
    domain=employer_domain(company,urls)
    if domain:return domain
    query=quote('"'+company+'" official company website')
    response=await fetch('https://www.bing.com/search?format=rss&q='+query,accept='application/rss+xml',max_bytes=300000,allow_url=free_contact_source)
    channel=ElementTree.fromstring(response.content).find('channel')
    if channel is None:raise RuntimeError('Employer search unavailable')
    items=channel.findall('item')
    return employer_domain(company,[item.findtext('link','') for item in items[:8]])


def same_site(url,domain):
    parts=urlsplit(url)
    return parts.scheme=='https' and parts.netloc in (domain,'www.'+domain)


class SiteRestricted(RuntimeError):
    """The employer explicitly denies access to public readers."""


async def site_read(url):
    try:
        response=await fetch(url,accept='text/html,text/plain',max_bytes=750000,allow_url=free_contact_source)
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code in (401,403) and same_site(str(exc.request.url),urlsplit(url).hostname):
            raise SiteRestricted from exc
        if exc.response.status_code in (404,410):return None
        raise
    return str(response.url),response.text


async def scan(name,domain,read=None):
    from .contact_email import EMAIL, GENERIC, PERSONAL
    read=read or site_read
    if domain in PERSONAL:return None
    proc=await asyncio.create_subprocess_exec('node',str(RUNNER),env={},stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.DEVNULL)
    try:
        def send(value):
            proc.stdin.write((json.dumps(value,ensure_ascii=False)+'\n').encode())
        send({'name':name,'domain':domain})
        pages={}
        for _ in range(7):
            line=await proc.stdout.readline()
            if not line:raise RuntimeError('OpenEnrich reader unavailable')
            request=json.loads(line)
            if 'result' in request:
                result=request['result']
                if not result:return None
                address=result['address']
                if not EMAIL.fullmatch(address) or address.split('@')[0] in GENERIC or not address.endswith('@'+domain):return None
                return {'address':address,'source_url':pages[result['url']],'quote':'OpenEnrich · Public'}
            url=request['url']
            page=await read(url) if same_site(url,domain) else None
            if page and not same_site(page[0],domain):
                raise RuntimeError('Employer website redirected to a different site')
            if page:
                pages[url]=page[0]
                html=page[1]
                if url=='https://'+domain+'/':
                    html=html.replace('https://www.'+domain+'/','https://'+domain+'/')
                send(html)
            else:send(None)
            await proc.stdin.drain()
        raise RuntimeError('OpenEnrich page limit reached')
    finally:
        proc.stdin.close()
        if proc.returncode is None:
            try:proc.kill()
            except ProcessLookupError:pass
        await proc.wait()


async def find(store,person):
    if len(person['name'].split())<2 or not person['company'].strip():return None
    async with asyncio.timeout(15):
        try:
            domain=await resolve(store,person)
            return await scan(person['name'],domain) if domain else None
        except (httpx.HTTPError,ElementTree.ParseError) as exc:
            raise RuntimeError('Employer website lookup unavailable') from exc

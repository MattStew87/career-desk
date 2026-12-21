"""Generate, test and maintain pure board-specific extraction programs.

Generated Python is restricted to an exact template with validated literal rules.
It cannot import, perform I/O, access credentials or execute arbitrary website text.
Network access stays in the bounded public reader. Versions and test evidence are
stored locally; only validated programs can become discovery sources.
"""
import asyncio
import hashlib
import json
import re
from urllib.parse import urljoin, urlsplit
from bs4 import BeautifulSoup
from .public_reader import read
from .store import now, dump

VERSION=1
PARSER_REVISION=3


def code_for(rules):
    return 'def read_page(html, url):\n    return extract(html, url, '+repr(rules)+')\n'


def validate(program):
    if not isinstance(program,dict):raise ValueError('Invalid reader program')
    if program.get('version')!=VERSION:raise ValueError('Unsupported reader version')
    rules=program.get('rules')
    if not isinstance(rules,list) or not 1<=len(rules)<=12:raise ValueError('Invalid reader rules')
    for rule in rules:
        if not isinstance(rule,dict) or set(rule)!={'host','prefix'}:raise ValueError('Invalid reader rule')
        if not isinstance(rule['host'],str) or not rule['host'] or len(rule['host'])>253:raise ValueError('Invalid host')
        if not isinstance(rule['prefix'],str) or not rule['prefix'].startswith('/') or len(rule['prefix'])>300:raise ValueError('Invalid path prefix')
    if program.get('code')!=code_for(rules):raise ValueError('Generated code differs from the approved template')
    return program


def _target(tag):
    return tag.get('data-job-url') or tag.get('href') or tag.get('data-href')


def _https_target(base,target):
    if not isinstance(target,str):return None
    try:
        absolute=urljoin(base,target);parsed=urlsplit(absolute)
        if parsed.scheme=='https' and parsed.hostname and not parsed.username and not parsed.password:
            return absolute,parsed
    except ValueError:
        pass
    return None


def role_links(html, url):
    """Read published role URLs and labels without executing page scripts."""
    from .roles import title_candidate
    from .posting_page import job_postings
    soup=BeautifulSoup(html[:4_000_000],'html.parser')
    labels={}
    for tag in soup.select('[id]'):
        labels.setdefault(tag['id'],[]).append(tag)
    for anchor in soup.select('a[href],[data-job-url],[data-href]'):
        if any(parent.name in ('nav','header','footer') for parent in anchor.parents):continue
        names=[anchor.get_text(' ',strip=True),anchor.get('aria-label',''),anchor.get('title','')]
        references=anchor.get('aria-labelledby','').split()
        if references and all(len(labels.get(key,[]))==1 for key in references):
            names.append(' '.join(labels[key][0].get_text(' ',strip=True) for key in references))
        if not any(title_candidate(name) for name in names):
            for parent in list(anchor.parents)[:3]:
                if parent.name in ('body','html'):break
                headings=parent.select('h2,h3,h4')
                targets={_target(tag) for tag in parent.select('a[href],[data-job-url],[data-href]')}
                if len(headings)==1 and targets=={_target(anchor)}:
                    names.append(headings[0].get_text(' ',strip=True))
                    break
        if not any(title_candidate(name) for name in names):continue
        target=_https_target(url,_target(anchor))
        if target:yield target
    for posting in job_postings(soup):
        title=posting.get('title')
        if not isinstance(title,str) or not title_candidate(title):continue
        target=_https_target(url,posting.get('url'))
        if target:yield target


def extract(html,url,rules):
    return list(dict.fromkeys(target for target, parsed in role_links(html, url)
                             if any(parsed.hostname == rule['host'] and
                                    parsed.path.startswith(rule['prefix']) for rule in rules)))


def execute(program,html,url):
    validate(program)
    namespace={'__builtins__':{},'extract':extract}
    # Exact-template validation above is mandatory; no general generated code runs.
    exec(compile(program['code'],'<generated-public-reader>','exec'),namespace)
    return namespace['read_page'](html,url)


def propose(url,html):
    """Synthesize path-family rules from role links, without model tokens."""
    host=urlsplit(url).hostname;rules=[]
    for target,p in role_links(html,url):
        if p.hostname!=host:continue
        prefix=p.path.rsplit('/',1)[0]+'/'
        if prefix=='/':
            family=re.match(r'/(?:careers?|jobs?|opportunities|positions|vacancies)[-_]',p.path,re.I)
            if not family:continue
            prefix=family[0]
        rule={'host':host,'prefix':prefix}
        if rule not in rules:rules.append(rule)
        if len(rules)>=12:break
    if not rules:raise ValueError('No supported role-link structure found')
    return {'version':VERSION,'board':url,'rules':rules,'code':code_for(rules)}


async def detail(url,company):
    from .discovery import parse_job_page
    from .roles import title_candidate
    final,html=await asyncio.wait_for(read(url),15)
    if urlsplit(final).hostname!=urlsplit(url).hostname:raise ValueError('Job redirected to a different host')
    job=await asyncio.to_thread(parse_job_page,final,html)
    if not title_candidate(job.get('title','')) or len(job.get('description',''))<200:raise ValueError('No complete job detail')
    normalize=lambda s:''.join(c for c in s.casefold() if c.isalnum())
    if job.get('company') and normalize(job['company'])!=normalize(company):raise ValueError('Employer does not match')
    if not str(job.get('location','')).strip():raise ValueError('Job location missing; cannot safely validate this reader')
    job['company']=company
    return job


async def build(company,url,diagnostics=None):
    diagnostics=diagnostics if diagnostics is not None else {}
    final,html=await read(url,require_links=True)
    if urlsplit(final).hostname!=urlsplit(url).hostname:raise ValueError('Board redirected to a different host')
    try:
        program=await asyncio.to_thread(propose,final,html)
    except ValueError:
        # Navigation links can satisfy require_links while jobs need rendering.
        final,html=await read(url,browser=True)
        if urlsplit(final).hostname!=urlsplit(url).hostname:raise ValueError('Board redirected to a different host')
        program=await asyncio.to_thread(propose,final,html)
    urls=await asyncio.to_thread(execute,program,html,final)
    diagnostics.update({'candidate':program,'sample_urls':urls[:2],'listing_sha256':hashlib.sha256(html.encode()).hexdigest()})
    if len(urls)<2:raise ValueError('Need two independent job pages to test a reader')
    # Test against real detail pages, not only the listing used to infer the rules.
    tasks=[asyncio.create_task(detail(u,company)) for u in urls[:2]]
    try:jobs=await asyncio.gather(*tasks)
    finally:
        for task in tasks:
            if not task.done():task.cancel()
        await asyncio.gather(*tasks,return_exceptions=True)
    if len({j['external_key'] for j in jobs})!=2:raise ValueError('Duplicate test jobs')
    fresh_url,fresh_html=await read(final,require_links=True)
    fresh=await asyncio.to_thread(execute,program,fresh_html,fresh_url)
    if not set(urls[:2]).issubset(fresh):raise ValueError('Reader did not reproduce its test results')
    if execute(program,'<a href="https://other.example/jobs/1">Software Engineer</a>',final):raise ValueError('Cross-host isolation failed')
    program['tests']={'parser_revision':PARSER_REVISION,'checked_at':now(),'sample_urls':urls[:2],'listing_sha256':hashlib.sha256(html.encode()).hexdigest(),'checks':['two_job_details','employer_match','repeat_read','cross_host_isolation']}
    return program


async def fetch_jobs(source):
    deadline=asyncio.get_running_loop().time()+65
    program=validate(json.loads(source['locator']))
    final,html=await read(program['board'],require_links=True)
    if urlsplit(final).hostname!=urlsplit(program['board']).hostname:raise ValueError('Board host changed')
    urls=await asyncio.to_thread(execute,program,html,final)
    if not urls:raise ValueError('Reader no longer finds roles; requires revalidation')
    from .discovery import detail_window,advance_window
    urls=await asyncio.to_thread(detail_window,source,urls,32)
    results=[]
    attempted=0
    for start in range(0,len(urls),3):
        if asyncio.get_running_loop().time()>deadline:
            source['_partial']=True
            break
        group=await asyncio.gather(*(detail(u,source['name']) for u in urls[start:start+3]),
                                   return_exceptions=True)
        attempted+=len(group)
        for item in group:
            if isinstance(item,Exception):
                if 'validation_limit' in source:raise item
                source['_partial']=True
            else:results.append(item)
    advance_window(source,attempted)
    if urls and not results:raise ValueError('Reader no longer returns valid details; requires revalidation')
    return results


def attempt_key(company,url):
    return 'reader_attempt:'+hashlib.sha256((company+'\n'+url).encode()).hexdigest()


def stopped(store,source):
    program=validate(json.loads(source['locator']))
    status=store.get(attempt_key(source['name'],program['board']),{})
    return status.get('state')=='unavailable' or status.get('attempts',0)>=3


async def maintain(store,company,url,*,controls,maintenance=False,source_id=None):
    """Persist candidate evidence, promote atomically, retain the previous version."""
    from .company_boards import paused
    key=attempt_key(company,url)
    previous=store.get(key,{})
    if previous.get('state')=='unavailable' or previous.get('attempts',0)>=3 or previous.get('next_attempt',0)>now():return None
    attempts=previous.get('attempts',0)+1
    if not maintenance and paused(store):return None
    stamp=now();folder=store.root/'evidence'/'generated-readers';folder.mkdir(exist_ok=True,mode=0o700)
    artifact=folder/(key.split(':')[1]+'-'+str(int(stamp*1000))+'.json')
    diagnostics={}
    # Reserve an attempt before I/O so interruption or a process restart cannot
    # reset the budget. A concurrent check sees the persisted cooldown.
    reserved={'company':company,'board':url,'state':'checking','attempts':attempts,'next_attempt':stamp+86400,'artifact':str(artifact.relative_to(store.root))}
    with store.connect(True) as con:
        row=con.execute('SELECT value FROM setting WHERE key=?',(key,)).fetchone()
        if (json.loads(row[0]) if row else {})!=previous:return None
        con.execute('INSERT INTO setting(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',(key,dump(reserved)))
    artifact.write_text(dump({'company':company,'board':url,'state':'checking','started_at':stamp}))
    try:
        program=await asyncio.wait_for(build(company,url,diagnostics),65)
        artifact.write_text(dump({'company':company,'candidate':program,'state':'validated'}))
        with store.connect(True) as con:
            current={k:json.loads(r[0]) if (r:=con.execute('SELECT value FROM setting WHERE key=?',(k,)).fetchone()) else None for k in controls}
            if current!=controls or (not maintenance and paused(store)):raise ValueError('Run controls changed')
            if source_id:
                source=con.execute('SELECT * FROM source WHERE id=?',(source_id,)).fetchone()
                if not source or not source['enabled'] or source['kind']!='generated':raise ValueError('Source changed or disabled')
                con.execute('UPDATE source SET locator=?,last_error=NULL WHERE id=?',(dump(program),source_id))
            else:
                existing=con.execute('SELECT id FROM source WHERE lower(name)=lower(?)',(company,)).fetchone()
                if existing:return existing['id']
                from .store import uid
                source_id=uid()
                con.execute('INSERT INTO source(id,kind,name,locator,enabled) VALUES(?,?,?,?,1)',(source_id,'generated',company,dump(program)))
        store.set(key,{'company':company,'board':url,'state':'validated','attempts':0,'next_attempt':stamp+86400,'artifact':str(artifact.relative_to(store.root))})
        store.event('reader','Generated reader passed tests',details={'source_id':source_id,'artifact':str(artifact.relative_to(store.root))})
        return source_id
    except asyncio.CancelledError:
        artifact.write_text(dump({'company':company,'board':url,'state':'interrupted','diagnostics':diagnostics}))
        store.set(key,{**reserved,'state':'exhausted' if attempts>=3 else 'interrupted','reason':'Check interrupted; attempt retained and cooldown applied'})
        raise
    except Exception as e:
        artifact.write_text(dump({'company':company,'board':url,'state':'failed','diagnostics':diagnostics,'error':str(e)[:500] if isinstance(e,ValueError) else type(e).__name__+': reader validation incomplete'}))
        store.set(key,{'company':company,'board':url,'reason':str(e)[:500] if isinstance(e,ValueError) else type(e).__name__+': reader validation incomplete','state':'unavailable' if isinstance(e,ValueError) else ('exhausted' if attempts>=3 else 'failed'),'attempts':attempts,'next_attempt':stamp+86400,'artifact':str(artifact.relative_to(store.root))})
        return None

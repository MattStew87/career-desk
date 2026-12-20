"""Discover reusable public employer sources without model calls or live code execution."""
import asyncio
from contextlib import nullcontext
import json
import re
from urllib.parse import quote,urljoin,urlsplit
from xml.etree import ElementTree as ET
from bs4 import BeautifulSoup
from .net import fetch,canonical_url
from .store import now,uid,dump
from .public_reader import read

AGGREGATORS={'linkedin.com','indeed.com','builtin.com','venturefizz.com','myhatchpad.com','news.ycombinator.com','wellfound.com','glassdoor.com','remotive.com','tally.so','typeform.com','forms.gle','docs.google.com','youtube.com','github.com'}


def normalized(value):return re.sub(r'[^a-z0-9]','',value.casefold())


def company_name(value):
    value=value.strip().strip('*').strip()
    value=re.sub(r'\s*\((?:https?://[^)]*|YC [^)]*|Series [^)]*)\)','',value).strip()
    if len(value)<2 or len(value)>80 or re.search(r'https?://|\bis hiring\b|\bwe.re\b|\bseeking\b|\bconfidential\b|\bstealth\b|\bupdate\b',value,re.I):return ''
    if re.fullmatch(r'(?:senior |full stack |backend |devops |AI integration )?(?:software )?engineer|early-stage startup|small company',value,re.I):return ''
    return value


def aggregate(url):
    h=(urlsplit(url).hostname or '').removeprefix('www.')
    return any(h==a or h.endswith('.'+a) for a in AGGREGATORS)


def board_page(url):
    p=urlsplit(url)
    if re.search(r'(?:^|[?&])(?:pid|jobid|job_id|gh_jid)=',p.query,re.I):return False
    return bool(re.search(r'/(?:careers?|jobs?|positions?|openings?)/?$',p.path,re.I) or (p.path in ('','/') and (p.hostname or '').split('.')[0] in ('careers','jobs')))


def names(store):
    return store.rows("SELECT company name FROM job WHERE company<>'' UNION SELECT name FROM company_lead WHERE state='new'")


def paused(store):
    return store.get('preferences',{}).get('paused',True) or store.get('application_drain',{}).get('enabled')


def record(store,company,state,attempted=(),sources=(),reason='',*,connection=None,hints=None):
    if state=='not_found' and hints is None:hints=hiring_links(store,company)
    # Merge under a write transaction so concurrent maintenance checks cannot lose results.
    with (nullcontext(connection) if connection is not None else store.connect(True)) as c:
        r=c.execute("SELECT value FROM setting WHERE key='company_board_checks'").fetchone()
        checks=json.loads(r[0]) if r else {}
        old=checks.get(company.casefold(),{})
        attempts=old.get('attempts',0)+1
        delay=min(7*86400,21600*2**min(attempts-1,5)) if state=='retry' else (30*86400 if state in ('ambiguous','not_found','needs_adapter') else 7*86400)
        checks[company.casefold()]={'state':state,'checked_at':now(),'next_check':now()+delay,'attempts':attempts,'auto_stopped':state in ('ambiguous','not_found','needs_adapter') or (attempts>=3 and state=='retry'),'checked_urls':list(attempted),'sources':list(sources),'reason':reason}
        if hints is not None:checks[company.casefold()]['hiring_links']=hints
        c.execute("INSERT INTO setting(key,value) VALUES('company_board_checks',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",(dump(checks),))
    return checks[company.casefold()]


def schedule(store):
    with store.read_snapshot():
        pending=list(_due_companies(store))
    for name in pending:
        store.enqueue('company_board',payload={'company':name},priority=30)


def _due_companies(store):
    if paused(store):return
    from .saic_review import identity
    checked=store.get('company_board_checks',{})
    for row in names(store):
        name=row['name'].strip()
        if identity(name):continue
        prior=checked.get(name.casefold(),{})
        if prior.get('state')=='not_found' and 'hiring_links' in prior:
            if set(hiring_links(store,name))-set(prior['hiring_links']):
                yield name
            continue
        if prior.get('auto_stopped') or prior.get('state') in ('ambiguous','not_found','needs_adapter'):continue
        if prior.get('next_check',0)>now():
            latest=store.one('SELECT max(created_at) stamp FROM job WHERE lower(company)=lower(?)',(name,))
            if prior.get('state') in ('found','existing','excluded') or not latest or (latest['stamp'] or 0)<=prior.get('checked_at',0):continue
        yield name


async def discover(store,company,*,maintenance=False):
    """maintenance is an explicit one-off source-only audit, never set by the worker."""
    from .saic_review import identity
    if identity(company) or (not maintenance and paused(store)):return
    prior=store.get('company_board_checks',{}).get(company.casefold(),{})
    if not maintenance and prior.get('state')=='not_found' and 'hiring_links' in prior:
        hints=set(hiring_links(store,company))-set(prior['hiring_links'])
        if hints:
            await replace_missing(store,None,None,company,prior)
            return store.get('company_board_checks',{}).get(company.casefold())
    if not maintenance and (prior.get('auto_stopped') or prior.get('state') in ('ambiguous','not_found','needs_adapter')):return prior
    controls={k:store.get(k) for k in ('preferences','application_drain')}
    attempted=[]
    try:
        return await asyncio.wait_for(_discover(store,company,maintenance,controls,attempted),150)
    except asyncio.CancelledError:raise
    except Exception as e:
        return record(store,company,'retry',attempted,reason=type(e).__name__+': public board check incomplete')


async def _discover(store,raw,maintenance,controls,attempted):
    from .discovery import source_from_url,fetch_source
    from .company_policy import excluded
    company=company_name(raw)
    if not company:return record(store,raw,'ambiguous',reason='Lead does not identify a clear company; retained without guessing')
    if excluded(store.get('profile',{}),{'company':company}):return record(store,raw,'excluded')
    known=[r for r in store.rows('SELECT id,name,enabled FROM source') if normalized(r['name'])==normalized(company)]
    if known:return record(store,raw,'existing',sources=[r['id'] for r in known],reason='Existing source retained, including its enabled/disabled choice')
    candidates,verified_boards,visited,had_error=await candidates_for(store,raw,company,attempted)
    added=[]
    for source in sorted(candidates.values(),key=lambda s:s['kind']=='careers')[:3]:
        existing=store.one('SELECT id,enabled FROM source WHERE kind=? AND lower(locator)=lower(?)',(source['kind'],source['locator']))
        if existing:return record(store,raw,'existing',attempted,[existing['id']],reason='Already configured; disabled sources are never re-enabled')
        attempted.append(source['kind']+':'+source['locator'])
        try:jobs=await asyncio.wait_for(fetch_source({**source,'validation_limit':2}),25)
        except Exception:had_error=True;continue
        if not jobs:continue
        if source['kind']=='careers' and not all(normalized(j.get('company',''))==normalized(company) for j in jobs):continue
        with store.connect(True) as c:
            current={k:json.loads(r[0]) if (r:=c.execute('SELECT value FROM setting WHERE key=?',(k,)).fetchone()) else None for k in controls}
            if current!=controls or (not maintenance and paused(store)):raise RuntimeError('Run controls changed')
            if c.execute('SELECT id FROM source WHERE kind=? AND lower(locator)=lower(?)',(source['kind'],source['locator'])).fetchone():continue
            sid=uid();c.execute('INSERT INTO source(id,kind,name,locator,enabled) VALUES(?,?,?,?,1)',(sid,source['kind'],company,source['locator']))
        added.append(sid)
    if not added and verified_boards:
        from .generated_readers import maintain
        sid=await maintain(store,company,verified_boards[0],controls=controls,maintenance=maintenance)
        if sid:added.append(sid)
    state='found' if added else ('retry' if had_error else ('needs_adapter' if candidates or visited else 'not_found'))
    result=record(store,raw,state,attempted,added,reason='' if added else 'No verified reusable feed found; no speculative source added')
    if added:store.event('company_board','Validated employer source added',details={'company':company,'sources':added,'checked_urls':attempted})
    return result


async def candidates_for(store,raw,company,attempted,missing=None,hints=()):
    from .discovery import source_from_url
    candidates={};pages=[];verified_boards=[];visited=set();had_error=False
    def collect(url,trusted=False):
        try:
            url=canonical_url(url)
            if aggregate(url):return
            kind,locator=source_from_url(url)
        except (ValueError,TypeError):return
        if kind in ('greenhouse','ashby','lever','lever_eu') and re.fullmatch(r'[\w-]{1,80}',locator) and locator not in ('embed','hatchit'):
            if missing:
                if kind==missing['kind'] and locator.lower()==missing['locator'].lower():return
                if normalized(locator)!=normalized(company):return
            # A shared recruiter/VC feed must not be relabeled as one employer.
            key=normalized(locator);name=normalized(company)
            if key==name or (min(len(key),len(name))>=4 and (key in name or name in key)):
                candidates[(kind,locator.casefold())]={'kind':kind,'locator':locator,'name':company}
        elif trusted and urlsplit(url).scheme=='https' and url not in pages:pages.append(url)
    for link in hints:collect(link,True)
    for job in ([] if missing else store.rows('SELECT url,apply_url FROM job WHERE lower(company)=lower(?) LIMIT 20',(raw,))):
        for url in (job['apply_url'],job['url']):collect(url,True)
    for lead in ([] if missing else store.rows('SELECT details FROM company_lead WHERE lower(name)=lower(?)',(raw,))):
        for url in json.loads(lead['details']).get('links',[])[:10]:
            collect(url,normalized(company) in normalized(urlsplit(url).hostname or ''))
    if missing and missing['kind']=='generated':
        pages.append(urljoin(json.loads(missing['locator'])['board'],'/'))
    if missing and missing['kind']=='careers':
        pages=[url for url in pages if url.rstrip('/')!=missing['locator'].rstrip('/')]
        if not candidates:pages.append(urljoin(missing['locator'],'/'))
    if not candidates and not pages:
        search='https://www.bing.com/search?format=rss&q='+quote('"'+company+'" official careers jobs')
        attempted.append(search)
        response=await fetch(search,accept='application/rss+xml')
        for item in ET.fromstring(response.content).findall('.//item')[:8]:
            url=item.findtext('link','');title=item.findtext('title','')
            if normalized(company) not in normalized(title):continue
            collect(url)
            host=(urlsplit(url).hostname or '').removeprefix('www.')
            if normalized(company) in normalized(host) and not aggregate(url):collect(url,True)
    while pages and len(visited)<5 and not any(k[0]!='careers' for k in candidates):
        url=pages.pop(0)
        if url in visited:continue
        visited.add(url);attempted.append(url)
        try:
            try:
                response=await asyncio.wait_for(fetch(url,accept='text/html'),12)
                final,html=str(response.url),response.text
            except Exception:
                final,html=await asyncio.wait_for(read(url,browser=True),20)
            if aggregate(final):continue
            soup=BeautifulSoup(html,'html.parser')
            anchors=soup.select('a[href]')
            if not any(re.search(r'career|jobs|positions|join',a.get('href','')+' '+a.get_text(),re.I) for a in anchors):
                try:
                    final,html=await asyncio.wait_for(read(url,browser=True),20)
                    soup=BeautifulSoup(html,'html.parser');anchors=soup.select('a[href]')
                except Exception:had_error=True
            identity=(urlsplit(final).hostname or '')+' '+(soup.title.get_text() if soup.title else '')+' '+' '.join(n.get_text(' ',strip=True) for n in soup.select('h1'))
            if normalized(company) not in normalized(identity):continue
            if missing and normalized(company) not in normalized(urlsplit(final).hostname or ''):continue
            if board_page(final):verified_boards.append(final)
            # ATS embeds and script configuration often hold the actual board link.
            for embedded in re.findall(r'https?://(?:boards\.greenhouse\.io|job-boards\.greenhouse\.io|jobs\.lever\.co|jobs\.ashbyhq\.com)/[A-Za-z0-9_./?=&%-]+',html.replace('\\/','/')):
                collect(embedded,True)
            for frame in soup.select('iframe[src]'):
                collect(urljoin(final,frame['src']),True)
            for a in anchors:
                target=urljoin(final,a['href'])
                try:kind,_=source_from_url(target)
                except ValueError:continue
                if kind!='careers':collect(target,True)
                elif re.search(r'careers|open positions|view.*jobs|join.*team',a.get_text(' ',strip=True),re.I) and urlsplit(target).hostname==urlsplit(final).hostname:
                    if target not in pages:pages.append(target)
            # A list of actual job-detail links is required, not a homepage's SEO JSON.
            joblinks=[urljoin(final,a['href']) for a in anchors if re.search(r'/jobs?/[^/?]+|/positions?/[^/?]+|/careers?/[^/?]+',urljoin(final,a['href'])) and len(a.get_text(strip=True))>5]
            is_detail=bool(re.search(r'"@type"\s*:\s*"JobPosting"',html))
            if joblinks and not is_detail and board_page(final):
                candidates.setdefault(('careers',final),{'kind':'careers','locator':canonical_url(final),'name':company})
            if not candidates:
                # Job-detail URLs commonly lead here; inspect the site's root for its careers link.
                root=urlsplit(final).scheme+'://'+urlsplit(final).netloc+'/'
                if root not in visited and root not in pages:pages.append(root)
        except Exception:had_error=True
    return candidates,verified_boards,visited,had_error


def hiring_links(store,company):
    """Collapse job URLs to board identities so another role cannot restart a failed search."""
    from .discovery import source_from_url
    links=set()
    def add(url):
        if not url:return
        try:
            kind,locator=source_from_url(url)
            if kind=='careers':
                if board_page(locator) and normalized(company) in normalized(urlsplit(locator).hostname or ''):
                    links.add(locator.split('?')[0].rstrip('/'))
            elif normalized(locator)==normalized(company):
                host={'greenhouse':'job-boards.greenhouse.io','ashby':'jobs.ashbyhq.com',
                      'lever':'jobs.lever.co','lever_eu':'jobs.eu.lever.co'}[kind]
                links.add('https://'+host+'/'+locator)
        except (TypeError,ValueError,KeyError):pass
    for row in store.rows('SELECT url,apply_url FROM job WHERE lower(company)=lower(?) ORDER BY created_at DESC LIMIT 40',(company,)):
        add(row['url']);add(row['apply_url'])
    for row in store.rows("SELECT details FROM company_lead WHERE lower(name)=lower(?) AND state='new' ORDER BY created_at DESC LIMIT 20",(company,)):
        for url in json.loads(row['details']).get('links',[])[:10]:add(url)
    return sorted(links)


async def replace_missing(store,source,status,raw=None,prior=None):
    from .discovery import fetch_source
    from .company_policy import excluded
    if source:raw=source['name']
    company=company_name(raw)
    if not company or paused(store) or excluded(store.get('profile',{}),{'company':company}):return False
    controls={k:store.get(k) for k in ('preferences','application_drain')}
    attempted=[]
    hints=hiring_links(store,raw)
    if source:
        hosts={'greenhouse':'job-boards.greenhouse.io','ashby':'jobs.ashbyhq.com',
               'lever':'jobs.lever.co','lever_eu':'jobs.eu.lever.co'}
        host=hosts.get(source['kind'])
        old_url=('https://'+host+'/'+source['locator'] if host else
                 json.loads(source['locator'])['board'] if source['kind']=='generated' else source['locator'])
        hints=sorted(set(hints)|{old_url.rstrip('/')})
    previous=set((prior or {}).get('hiring_links',[]))
    fresh=sorted(set(hints)-previous-({old_url.rstrip('/')} if source else set()))
    missing=source or {'kind':'unregistered','locator':''}
    reason='No verified replacement found'
    async def search():
        nonlocal reason
        candidates,_,_,errors=await candidates_for(store,raw,company,attempted,missing,fresh)
        if errors:reason='Some public pages could not be read'
        for candidate in sorted(candidates.values(),key=lambda s:s['kind']=='careers')[:3]:
            key=(candidate['kind'],candidate['locator'])
            if store.one('SELECT id FROM source WHERE kind=? AND lower(locator)=lower(?)',key):continue
            attempted.append(':'.join(key))
            try:jobs=await asyncio.wait_for(fetch_source(candidate),25)
            except Exception as exc:
                reason='Candidate unavailable ('+type(exc).__name__+')'
                continue
            if jobs and all(normalized(j.get('company',''))==normalized(company)
                            and all((j.get(k) or '').strip() for k in ('title','location','description'))
                            and all((j.get(k) or '').startswith('https://') for k in ('url','apply_url')) for j in jobs):
                return candidate,len(jobs)
            reason='Candidate empty or missing verified job details'
    try:result=await asyncio.wait_for(search(),90)
    except Exception as exc:
        result=None
        reason='Replacement search incomplete ('+type(exc).__name__+')'
    with store.connect(True) as c:
        if paused(store) or any(store.get(k)!=v for k,v in controls.items()):return False
        if source:
            row=c.execute('SELECT * FROM source WHERE id=?',(source['id'],)).fetchone()
            if not row or dict(row)!=source:return False
        elif (store.get('company_board_checks',{}).get(raw.casefold())!=prior or
              any(normalized(r['name'])==normalized(company) for r in c.execute('SELECT name FROM source'))):
            return False
        if result:
            candidate,count=result
            if c.execute('SELECT id FROM source WHERE kind=? AND lower(locator)=lower(?)',(candidate['kind'],candidate['locator'])).fetchone():
                result=None
                reason='Replacement already configured'
        if result and not source:
            c.execute('INSERT INTO source(id,kind,name,locator,enabled,count,last_checked) VALUES(?,?,?,?,1,?,?)',
                      (uid(),candidate['kind'],raw,candidate['locator'],count,now()))
        elif result:
            c.execute('UPDATE source SET kind=?,locator=?,count=?,last_error=NULL,last_checked=? WHERE id=?',
                      (candidate['kind'],candidate['locator'],count,now(),source['id']))
            reason='Verified replacement board'
        elif source:
            # Archive the entire registration in the event below, in this transaction.
            c.execute('DELETE FROM source WHERE id=?',(source['id'],))
        ids=[r['id'] for r in c.execute('SELECT id,name FROM source') if normalized(r['name'])==normalized(company)]
        state='found' if result else ('existing' if ids else 'not_found')
        message=f'HTTP {status}. {reason}' if status else reason
        record(store,raw,state,attempted,ids,message,connection=c,hints=sorted(previous.union(hints)))
        if source:
            retired=store.get('retired_boards',{})
            retired[source['kind']+':'+source['locator'].lower()]=now()
            c.execute("INSERT OR REPLACE INTO setting(key,value) VALUES('retired_boards',?)",(dump(retired),))
        details={'previous':source,'status':status,'attempted':attempted,'replacement':result[0] if result else None}
        c.execute('INSERT INTO event(id,kind,text,details,created_at) VALUES(?,?,?,?,?)',
                  (uid(),'source_repair',raw+' · '+message,dump(details),now()))
        watch=store.get('company_watchlist',[])
        for item in watch:
            if normalized(item['name'])==normalized(company):
                item['state']='Validated source enabled' if result else ('No validated engineering feed yet' if not ids else item['state'])
                item['checked_at']=now()
                c.execute("UPDATE setting SET value=? WHERE key='company_watchlist'",(dump(watch),))
    return True

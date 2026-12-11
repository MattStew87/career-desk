"""Find and validate an employer board when a company enters Career Desk."""
import asyncio
import json
import re
from urllib.parse import quote, urljoin, urlsplit
from xml.etree import ElementTree as ET
from bs4 import BeautifulSoup
from .net import fetch
from .store import now, uid


def schedule(store):
    if store.get('preferences',{}).get('paused',True) or store.get('application_drain',{}).get('enabled'):return
    checked=store.get('company_board_checks',{})
    names=store.rows("SELECT company name FROM job WHERE company<>'' UNION SELECT name FROM company_lead WHERE state='new'")
    known={r['name'].casefold() for r in store.rows('SELECT name FROM source')}
    for row in names:
        name=row['name'].strip()
        from .company_policy import excluded
        if excluded(store.get('profile',{}),{'company':name}):continue
        prior=checked.get(name.casefold(),{})
        if name.casefold() in known or prior.get('next_check',0)>now():continue
        store.enqueue('company_board',payload={'company':name},priority=30)


def normalized(value):return re.sub(r'[^a-z0-9]','',value.casefold())


async def discover(store,company):
    from .discovery import source_from_url, fetch_source
    from .company_policy import excluded
    if excluded(store.get('profile',{}),{'company':company}):return
    if store.one('SELECT id FROM source WHERE lower(name)=lower(?)',(company,)):return
    if store.get('preferences',{}).get('paused',True) or store.get('application_drain',{}).get('enabled'):return
    candidates={};pages=[];attempted=[]
    def collect(url,trusted=False):
        try:kind,locator=source_from_url(url)
        except ValueError:return
        if kind in ('greenhouse','ashby','lever','lever_eu') and re.fullmatch(r'[\w-]{1,80}',locator) and locator!='embed':
            if trusted or normalized(locator)==normalized(company):candidates[(kind,locator.casefold())]={'kind':kind,'locator':locator,'name':company}
        elif trusted and urlsplit(url).scheme=='https':pages.append(url)
    for job in store.rows('SELECT url,apply_url FROM job WHERE lower(company)=lower(?) LIMIT 20',(company,)):
        for url in (job['url'],job['apply_url']):
            # Aggregators are never evidence of an employer-owned careers page.
            if urlsplit(url).hostname not in ('www.linkedin.com','linkedin.com','www.indeed.com','indeed.com'):collect(url,True)
    for lead in store.rows('SELECT details FROM company_lead WHERE lower(name)=lower(?)',(company,)):
        for url in json.loads(lead['details']).get('links',[])[:10]:collect(url,True)
    try:
        if not candidates:
            search='https://www.bing.com/search?format=rss&q='+quote('"'+company+'" official careers jobs')
            attempted.append(search)
            response=await fetch(search,accept='application/rss+xml')
            for item in ET.fromstring(response.content).findall('.//item')[:8]:
                url=item.findtext('link','');title=item.findtext('title','')
                if normalized(company) not in normalized(title):continue
                collect(url)
                host=urlsplit(url).hostname or ''
                if normalized(company) in normalized(host) and re.search(r'career|jobs|join',url,re.I):pages.append(url)
        visited=set()
        while pages and len(visited)<5:
            url=pages.pop(0)
            if url in visited:continue
            visited.add(url)
            attempted.append(url)
            try:
                response=await fetch(url,accept='text/html');soup=BeautifulSoup(response.text,'html.parser')
                for a in soup.select('a[href]'):
                    target=urljoin(str(response.url),a['href'])
                    try:kind,_=source_from_url(target)
                    except ValueError:continue
                    if kind!='careers':collect(target,True)
                    elif re.search(r'careers|open positions|view.*jobs',a.get_text(' ',strip=True),re.I) and urlsplit(target).hostname==urlsplit(str(response.url)).hostname:
                        if target not in pages:pages.append(target)
                # Structured job pages allow the existing generic careers reader.
                if soup.select('script[type="application/ld+json"]') and re.search(r'career|jobs',url,re.I):
                    candidates.setdefault(('careers',url),{'kind':'careers','locator':url,'name':company})
            except Exception:continue
        added=[]
        for source in list(candidates.values())[:6]:
            if store.one('SELECT id FROM source WHERE kind=? AND lower(locator)=lower(?)',(source['kind'],source['locator'])):continue
            try:jobs=await asyncio.wait_for(fetch_source(source),40)
            except Exception:continue
            if not jobs:continue
            with store.connect(True) as c:
                # A user may pause automation while the board request is in flight.
                prefs=c.execute("SELECT value FROM setting WHERE key='preferences'").fetchone()
                drain=c.execute("SELECT value FROM setting WHERE key='application_drain'").fetchone()
                if not prefs or json.loads(prefs['value']).get('paused',True) or (drain and json.loads(drain['value']).get('enabled')):return
                if c.execute('SELECT id FROM source WHERE kind=? AND lower(locator)=lower(?)',(source['kind'],source['locator'])).fetchone():continue
                sid=uid();c.execute('INSERT INTO source(id,kind,name,locator,enabled,last_checked,count) VALUES(?,?,?,?,1,?,?)',(sid,source['kind'],company,source['locator'],now(),len(jobs)))
            added.append(sid)
        outcome='found' if added else 'not_found'
        store.event('company_board','Company job board added' if added else 'Company board search completed; no new validated source.',details={'company':company,'sources':added,'checked_urls':attempted})
    except Exception:outcome='retry'
    checked=store.get('company_board_checks',{})
    checked[company.casefold()]={'state':outcome,'checked_at':now(),'next_check':now()+(21600 if outcome=='retry' else 7*86400)}
    store.set('company_board_checks',checked)

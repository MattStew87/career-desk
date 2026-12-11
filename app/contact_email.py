"""Public professional contact details, with source evidence; never sends mail."""
import asyncio
import re
from urllib.parse import quote, urlsplit
from .net import fetch, plain
from .store import now, dump

EMAIL=re.compile(r'(?<![\w.+-])[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}(?![\w.-])',re.I)
PERSONAL={'gmail.com','yahoo.com','hotmail.com','outlook.com','icloud.com','proton.me','protonmail.com','aol.com'}
GENERIC={'info','hello','support','careers','jobs','recruiting','privacy','press','sales','contact','noreply','no-reply'}
SCHEMA='''CREATE TABLE IF NOT EXISTS contact_email(person_id TEXT PRIMARY KEY REFERENCES person(id),state TEXT NOT NULL,address TEXT NOT NULL DEFAULT '',source_url TEXT NOT NULL DEFAULT '',quote TEXT NOT NULL DEFAULT '',checked_at REAL NOT NULL,next_check REAL NOT NULL);'''


def extract(person,page):
    """Require a named contact block, a business domain and an unambiguous address."""
    text=page.get('text','');name=person['name'].casefold();company=person['company'].casefold()
    host=(urlsplit(page.get('url','')).hostname or '').lower()
    if not host or host.endswith(('bing.com','google.com','rocketreach.co','zoominfo.com','apollo.io')):return None
    if not name or not company or company not in text.casefold():return None
    names=[v for v in re.findall(r'[a-z]+',name) if len(v)>1]
    hits=[]
    for m in EMAIL.finditer(text):
        address=m[0].lower();local,domain=address.split('@')
        if domain in PERSONAL or local in GENERIC or not any(n in re.sub(r'[^a-z]','',local) for n in names):continue
        # Keep person and address together, rather than matching anyone on a directory.
        start=max(text.rfind('\n\n',0,m.start())+2, m.start()-180)
        end=text.find('\n\n',m.end());end=min(end if end>=0 else len(text),m.end()+180)
        context=text[start:end]
        if name not in context.casefold():continue
        hits.append({'address':address,'source_url':page['url'],'quote':context.strip()})
    unique={h['address']:h for h in hits}
    return next(iter(unique.values())) if len(unique)==1 else None


async def lookup(person,read):
    """At most one profile, one search and three source pages per contact."""
    try:
        page=await read(person['url'])
        found=extract(person,page)
        if found:return found
    except Exception:pass
    search=await read('https://www.bing.com/search?q='+quote('"'+person['name']+'" "'+person['company']+'" email contact'))
    seen={person['url']}
    for link in search.get('links',[])[:12]:
        url=link.get('url','')
        from urllib.parse import parse_qs
        import base64
        parts=urlsplit(url)
        if parts.hostname in ('bing.com','www.bing.com') and parts.path.startswith('/ck/'):
            encoded=parse_qs(parts.query).get('u',[''])[0]
            if encoded.startswith('a1'):
                try:url=base64.urlsafe_b64decode(encoded[2:]+'===').decode()
                except (ValueError,UnicodeError):continue
        host=(urlsplit(url).hostname or '').lower()
        if url in seen or not host or host.endswith(('bing.com','google.com','linkedin.com','rocketreach.co','zoominfo.com','apollo.io')):continue
        seen.add(url)
        if len(seen)>4:break
        try:found=extract(person,await read(url))
        except Exception:continue
        if found:return found
    return None


def save(store,pid,result,state='not_found'):
    stamp=now()
    store.execute('INSERT INTO contact_email VALUES(?,?,?,?,?,?,?) ON CONFLICT(person_id) DO UPDATE SET state=excluded.state,address=excluded.address,source_url=excluded.source_url,quote=excluded.quote,checked_at=excluded.checked_at,next_check=excluded.next_check',
                  (pid,'found' if result else state,(result or {}).get('address',''),(result or {}).get('source_url',''),(result or {}).get('quote',''),stamp,stamp+(86400 if state=='retry' else 30*86400)))


async def check(store,pid,read=None):
    from bs4 import BeautifulSoup
    from urllib.parse import urljoin
    from . import networking
    person=next((p for p in networking.people(store,group='jobs') if p['id']==pid),None)
    if not person:return
    async def public_read(url):
        response=await fetch(url,accept='text/html',max_bytes=1000000)
        soup=BeautifulSoup(response.text,'html.parser')
        return {'url':str(response.url),'text':plain(response.text),'links':[{'url':urljoin(str(response.url),a['href'])} for a in soup.select('a[href]')]}
    try:result=await asyncio.wait_for(lookup(person,read or public_read),60)
    except Exception:save(store,pid,None,'retry');return
    save(store,pid,result)


def schedule(store):
    from . import networking
    if store.get('preferences',{}).get('paused',True) or store.get('application_drain',{}).get('enabled'):return
    for p in networking.people(store,group='jobs',compact=True):
        row=store.one('SELECT next_check FROM contact_email WHERE person_id=?',(p['id'],))
        if not row or row['next_check']<=now():store.enqueue('contact_email',payload={'person_id':p['id']},priority=25)

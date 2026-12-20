"""Professional email lookup and attribution. Never sends mail."""
import asyncio
import re
from urllib.parse import quote, urlsplit
from .net import fetch, plain, free_contact_source
from .store import now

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
    names=re.findall(r'[a-z]+',name)
    if len(names)<2:return None
    first,last=names[0],names[-1]
    handles={first+last,last+first,first[0]+last,first+last[0],''.join(names)}
    hits=[]
    for m in EMAIL.finditer(text):
        address=m[0].lower();local,domain=address.split('@')
        handle=re.sub(r'[._-]','',local)
        if domain in PERSONAL or local in GENERIC or handle not in handles|{first}:continue
        # Keep person and address together, rather than matching anyone on a directory.
        start=max(0,text.rfind('\n\n',0,m.start()),m.start()-180)
        end=text.find('\n\n',m.end());end=min(end if end>=0 else len(text),m.end()+180)
        context=text[start:end]
        if name not in context.casefold():continue
        if handle==first and name not in text[start:m.start()].split('\n')[-1].casefold():continue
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
    store.execute("""INSERT INTO contact_email VALUES(?,?,?,?,?,?,?) ON CONFLICT(person_id) DO UPDATE SET
                  state=excluded.state,address=excluded.address,source_url=excluded.source_url,quote=excluded.quote,
                  checked_at=excluded.checked_at,next_check=excluded.next_check WHERE contact_email.state!='opt_out'""",
                  (pid,'found' if result else state,(result or {}).get('address',''),(result or {}).get('source_url',''),(result or {}).get('quote',''),stamp,stamp+(86400 if state=='retry' else 30*86400)))


HUNTER_ERRORS={
    'auth':'Check your Hunter API key in Connections.',
    'quota':'Hunter’s free allowance is exhausted. Free site searches still work.',
    'plan':'Hunter requires a Free plan without extra credits.',
    'rate':'Hunter is rate limited. Try again in 15 minutes.',
    'temporary':'Hunter is unavailable. Try again in 15 minutes.',
    'opt_out':'This contact has opted out of email lookup.',
}
_looking_up=set()


def hunter_status(store):
    connected=bool(store.one("SELECT 1 FROM secret WHERE key='hunter_key'"))
    block=store.get('hunter_block',{})
    blocked=block.get('code')=='auth' or block.get('until',0)>now()
    return {'connected':connected,'error':HUNTER_ERRORS[block['code']] if blocked and connected else ''}


def active_contact(store,pid):
    from . import networking
    return next(iter(networking.people(store,group='jobs',person_id=pid)),None)


async def public_read(url):
    from bs4 import BeautifulSoup
    from urllib.parse import urljoin
    response=await fetch(url,accept='text/html',max_bytes=1000000,allow_url=free_contact_source)
    soup=BeautifulSoup(response.text,'html.parser')
    return {'url':str(response.url),'text':plain(response.text),
            'links':[{'url':urljoin(str(response.url),a['href']),'label':a.get_text(' ',strip=True)[:220]}
                     for a in soup.select('a[href]',limit=160)]}


def paused(store):
    return store.get('preferences',{}).get('paused',True) or store.get('application_drain',{}).get('enabled')


async def check(store,pid,read=None,*,public_checked=False,manual=False):
    """Every entry point uses public sources, OpenEnrich, then the guarded free plan."""
    from . import hunter, openenrich
    if not manual and paused(store):return
    person=active_contact(store,pid)
    if not person:
        if manual:raise ValueError('Choose an active job contact.')
        return
    prior=store.one('SELECT state,next_check FROM contact_email WHERE person_id=?',(pid,)) or {}
    known=prior.get('state')=='found'
    if prior.get('state')=='opt_out' or (known and (manual or public_checked)):return
    if prior.get('next_check',0)>now() and (not manual or prior.get('state')=='hunter_miss'):return
    token=(store.path,pid)
    if token in _looking_up:
        if manual:raise ValueError('A lookup is already in progress.')
        return

    def eligible():
        if not manual and paused(store):return False
        current=active_contact(store,pid)
        if not current or any(current[k]!=person[k] for k in ('name','company','url')):return False
        return (current['email_contact'] or {}).get('state') not in ('found','opt_out')

    _looking_up.add(token)
    try:
        if not public_checked:
            try:
                result=await asyncio.wait_for(lookup(person,read or public_read),20)
                public_checked=True
            except Exception:result=None
            if known:
                if result:save(store,pid,result)
                else:store.execute('UPDATE contact_email SET next_check=? WHERE person_id=?',(now()+30*86400,pid))
                return
            if not eligible():return
            if result:
                save(store,pid,result)
                return
        restricted=False
        try:
            result=await openenrich.find(store,person)
        except openenrich.SiteRestricted:
            if not manual:
                if eligible():save(store,pid,None,'retry')
                return
            restricted=True
            result=None
        except (OSError,TimeoutError,RuntimeError,ValueError):
            if eligible():save(store,pid,None,'retry')
            if manual:raise ValueError('OpenEnrich was unavailable. Hunter was skipped.') from None
            return
        if not eligible():return
        if result:
            save(store,pid,result)
            return
        if not public_checked:
            save(store,pid,None,'retry')
            if manual:raise ValueError('Public search was unavailable. Hunter was skipped.')
            return
        key=store.secret('hunter_key')
        error=hunter_status(store)['error'] if key else ''
        if not key or error:
            save(store,pid,None,'not_found')
            if error and manual:raise ValueError(error)
            if restricted:raise ValueError('The employer blocks public lookups. No public email found. Hunter is disconnected.')
            return
        try:
            result=await hunter.find(store,key,person)
        except hunter.HunterError as exc:
            if exc.code=='opt_out':
                save(store,pid,None,'opt_out')
            elif key==store.secret('hunter_key'):
                delay=86400 if exc.code=='quota' else 900
                store.set('hunter_block',{'code':exc.code,'until':now()+delay})
                if eligible():save(store,pid,None,'retry')
            if manual:raise ValueError(HUNTER_ERRORS[exc.code]) from None
            return
        if eligible() and key==store.secret('hunter_key'):
            save(store,pid,result,'hunter_miss')
    finally:
        _looking_up.discard(token)


def schedule(store):
    from . import networking
    if paused(store):return
    for p in networking.people(store,group='jobs',compact=True):
        row=store.one('SELECT state,next_check FROM contact_email WHERE person_id=?',(p['id'],))
        if row and row['state']=='opt_out':continue
        if not row or row['next_check']<=now():store.enqueue('contact_email',payload={'person_id':p['id']},priority=25)

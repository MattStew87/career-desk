"""Find a public work sample for a named contact using the read-only research browser."""
import asyncio
import base64
import json
import re
from urllib.parse import parse_qs, quote, urlsplit

from .net import canonical_url
from .research_access import ResearchUnavailable
from .store import now, dump

WORK_PATH = re.compile(r'/(blog|engineering|talks?|speakers?|posts?|articles?|events?|podcasts?|videos?|webinars?|research)(?:/|$)', re.I)


def _article(url):
    parts=urlsplit(url)
    if parts.hostname in ('www.bing.com','bing.com') and parts.path.startswith('/ck/'):
        target=parse_qs(parts.query).get('u',[''])[0]
        if not target.startswith('a1'):
            return None
        url=base64.urlsafe_b64decode(target[2:]+'===').decode()
        parts=urlsplit(url)
    if parts.scheme!='https' or not WORK_PATH.search(parts.path):
        return None
    host=parts.hostname or ''
    if any(host==s or host.endswith('.'+s) for s in ('linkedin.com','indeed.com','bing.com','facebook.com')):
        return None
    return canonical_url(url)


def _sample(page,person):
    url=_article(page['url'])
    text=' '.join(page.get('text','').split())
    name=person['name'].casefold()
    pos=text.casefold().find(name)
    if not url or not 0<=pos<3500:
        return None
    excerpt=text[max(0,pos-300):pos+2000]
    company=person['company'].casefold()
    if company not in excerpt.casefold() and company not in (urlsplit(url).hostname or '').split('.'):
        return None
    if len(excerpt)<140:
        return None
    return {'url':url,'context':excerpt,'checked_at':now(),'kind':'public_work'}


async def find(person,read):
    query=f'"{person["name"]}" "{person["company"]}" engineering blog OR talk'
    search=await read('https://www.bing.com/search?q='+quote(query))
    seen=set()
    for link in search.get('links',[])[:30]:
        try:
            url=_article(link.get('url',''))
            if not url or url in seen:
                continue
            if len(seen)>=2:
                break
            seen.add(url)
            sample=_sample(await read(url),person)
            if sample:
                return sample
        except (ValueError,ResearchUnavailable):
            continue


async def enrich(store,research,person,sources):
    key='contact-work:'+person['id']
    if (len(person['name'].split())<2 or not person['company'].strip()
            or store.get('research_browser_mode')!='research' or research.lock.locked()
            or any(s.get('kind')=='public_work' for s in sources)):
        return
    async def read(url):
        return await research.client.call('read',url=url)
    async with research.lock:
        if store.one("SELECT 1 FROM result_cache WHERE key=? AND created_at>?",(key,now()-7*86400)):
            return
        store.execute('INSERT OR REPLACE INTO result_cache VALUES(?,?,?)',(key,'{}',now()))
        try:
            sample=await asyncio.wait_for(find(person,read),10)
        except (ResearchUnavailable,TimeoutError,ValueError):
            return
    if sample:
        with store.connect(True) as db:
            row=db.execute('SELECT sources FROM person WHERE id=?',(person['id'],)).fetchone()
            if not row:
                return
            sources[:]=[sample,*json.loads(row[0])]
            db.execute('UPDATE person SET sources=? WHERE id=?',(dump(sources),person['id']))

"""Import individual job postings linked in HN hiring comments."""
import asyncio
import hashlib
import re
from bs4 import BeautifulSoup
from .net import fetch,plain
from .store import dump,now


def comment_jobs(node):
    if node.get('deleted') or node.get('dead'): return []
    text=plain(node.get('text',''));header=text.split('\n')[0]
    if not text or re.search(r'\b(?:not hiring|positions? (?:are )?filled|no longer hiring)\b',header,re.I):return []
    soup=BeautifulSoup(node.get('text',''),'html.parser')
    urls=list(dict.fromkeys(a['href'] for a in soup.select('a[href]') if a['href'].startswith(('https://','http://'))))
    from .discovery import source_from_url
    jobs=[]
    for url in urls:
        kind,_=source_from_url(url)
        if kind in ('ashby','greenhouse','lever','lever_eu') and re.search(r'(?:/jobs/\d+|/[0-9a-f]{8}-[0-9a-f-]+)(?:[/?#]|$)',url,re.I):
            jobs.append(url)
    return jobs


async def hiring_comments(store):
    from .discovery import import_url
    from .matching import hard_exclusion
    from .roles import title_candidate
    data=(await fetch('https://hacker-news.firebaseio.com/v0/user/whoishiring.json')).json()
    threads=[]
    for item in data.get('submitted',[])[:12]:
        node=(await fetch(f'https://hacker-news.firebaseio.com/v0/item/{int(item)}.json')).json() or {}
        if node.get('title','').startswith('Ask HN: Who is hiring?'):
            threads.append(node)
            if len(threads)==2:break
    seen=store.get('hn_comment_versions',{});added=0
    for thread in threads:
        # Direct employer comments only; replies are not separate opportunities.
        semaphore=asyncio.Semaphore(4)
        async def read(cid):
            async with semaphore:return (await fetch(f'https://hacker-news.firebaseio.com/v0/item/{int(cid)}.json')).json() or {}
        ids=thread.get('kids',[])[:1200]
        for offset in range(0,len(ids),20):
            if store.get('preferences',{}).get('paused',True):return added
            results=await asyncio.gather(*(read(cid) for cid in ids[offset:offset+20]),return_exceptions=True)
            for node in results:
                if isinstance(node,Exception) or not node.get('id'):continue
                key=str(node['id']);version=hashlib.sha256(dump(node).encode()).hexdigest()
                if seen.get(key)==version:continue
                urls=comment_jobs(node)
                for url in urls:
                    try:
                        job=await import_url(url)
                        if not title_candidate(job['title']) or hard_exclusion(job,store.get('profile',{})):continue
                        job['source']='hn:'+str(thread['id']);job['status']='discovered'
                        jid,new=store.upsert_job(job)
                        if new:store.enqueue('evaluate',jid);added+=1
                    except Exception:pass
                seen[key]=version
    store.set('hn_comment_versions',dict(list(seen.items())[-3000:]));store.set('hn_checked_at',now())
    return added

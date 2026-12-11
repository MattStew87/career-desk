"""Free early signals: HN hiring comments and optional SEC company leads."""
import asyncio
import hashlib
import re
from datetime import datetime,timedelta,timezone
from bs4 import BeautifulSoup
from .net import fetch,plain
from .store import dump,now


def comment_jobs(node):
    if node.get('deleted') or node.get('dead'): return [],[]
    text=plain(node.get('text',''));header=text.split('\n')[0]
    if not text or re.search(r'\b(?:not hiring|positions? (?:are )?filled|no longer hiring)\b',header,re.I):return [],[]
    company=re.split(r'\s*[|—]\s*',header)[0][:150]
    soup=BeautifulSoup(node.get('text',''),'html.parser')
    urls=list(dict.fromkeys(a['href'] for a in soup.select('a[href]') if a['href'].startswith(('https://','http://'))))
    from .discovery import source_from_url,job_key
    jobs=[]
    for url in urls:
        kind,_=source_from_url(url)
        # Board-level links are expansion candidates, never fake job postings.
        if kind in ('ashby','greenhouse','lever','lever_eu') and re.search(r'(?:/jobs/\d+|/[0-9a-f]{8}-[0-9a-f-]+)(?:[/?#]|$)',url,re.I):
            jobs.append(url)
    lead={'id':'hn:'+str(node['id']),'name':company,'url':'https://news.ycombinator.com/item?id='+str(node['id']),'text':text[:16000],'links':urls[:30],'posted_at':node.get('time')}
    return jobs,[lead]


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
                urls,leads=comment_jobs(node)
                if not leads:
                    store.execute("UPDATE company_lead SET state='closed' WHERE id=?",('hn:'+key,))
                for lead in leads:
                    store.execute("INSERT INTO company_lead VALUES(?,?,?,?,?,'new',?) ON CONFLICT(id) DO UPDATE SET details=excluded.details",(lead['id'],lead['name'],'Hacker News',lead['url'],dump(lead),now()))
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


def form_d_candidates(text):
    for line in text.splitlines():
        parts=line.split('|')
        if len(parts)!=5:continue
        cik,name,form,date,path=parts
        if form!='D' or re.search(r'\b(?:fund|trust|capital partners|investment partners|real estate)\b',name,re.I):continue
        if not re.fullmatch(r'edgar/data/\d+/[\d-]+\.txt',path):continue
        yield {'id':'sec:'+path,'name':name,'url':'https://www.sec.gov/Archives/'+path,'date':date,'cik':cik}


async def funding_leads(store):
    contact=store.get('preferences',{}).get('sec_contact') or store.get('profile',{}).get('email','')
    if not re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+',contact):raise ValueError('A contact email is required for SEC access')
    headers={'User-Agent':'CareerDesk personal research '+contact}
    for delta in range(1,5):
        day=datetime.now(timezone.utc)-timedelta(days=delta)
        if day.weekday()>4:continue
        key='sec_checked:'+day.strftime('%Y%m%d')
        if store.get(key):continue
        url=f'https://www.sec.gov/Archives/edgar/daily-index/{day.year}/QTR{(day.month-1)//3+1}/master.{day:%Y%m%d}.idx'
        index=await fetch(url,accept='text/plain',headers=headers)
        for lead in list(form_d_candidates(index.text))[:40]:
            await asyncio.sleep(.5)  # At most 2/sec, below SEC's 10/sec maximum.
            if store.one('SELECT id FROM company_lead WHERE id=?',(lead['id'],)):continue
            filing=(await fetch(lead['url'],accept='text/plain',headers=headers)).text
            if re.search(r'<isAmendment>\s*true|<isInvestmentFund>\s*true',filing,re.I):continue
            if not re.search(r'<industryGroupType>[^<]*(?:Technology|Computers|Other Technology|Telecommunications)',filing,re.I):continue
            lead['note']='New Form D filing; funding signal only, not a confirmed open role or completed funding round.'
            store.execute("INSERT OR IGNORE INTO company_lead VALUES(?,?,?,?,?,'new',?)",(lead['id'],lead['name'],'SEC Form D',lead['url'],dump(lead),now()))
        store.set(key,now())

"""Stage supported alert links and employer leads. No inbox-triggered browser activity."""
from collections import Counter
from datetime import date
import json
import re
from urllib.parse import urlsplit

from . import company_boards, discovery, saic_review, wellfound
from .job_links import board_job_key, posting_url
from .store import dump, now


def provider(value):
    if wellfound.sender(value):return 'Wellfound'
    address=value.strip()
    display=re.fullmatch(r'[^<>,@\r\n]*<([^<>]+)>',address)
    address=(display[1] if display else address).lower()
    if re.fullmatch(r'[\w.+-]+@(?:[a-z0-9-]+\.)*joinhandshake\.com',address,re.ASCII):
        return 'Handshake'
    if address in ('jobs-noreply@linkedin.com','jobalerts-noreply@linkedin.com'):
        return 'LinkedIn'
    return None


def _postings(platform,body):
    urls={} if platform=='LinkedIn' else dict.fromkeys(wellfound.safe_postings(body))
    if platform in ('Handshake','LinkedIn'):
        seen=set()
        for match in wellfound._URL.finditer(wellfound._bounded(body)):
            url=match[1].rstrip('.,;')
            try:
                host=urlsplit(url).hostname or ''
                if platform=='Handshake' and not (host=='joinhandshake.com' or host.endswith('.joinhandshake.com')):continue
                if platform=='LinkedIn' and host not in ('www.linkedin.com','linkedin.com'):continue
                key=board_job_key(url)
            except ValueError:
                continue
            if key and key not in seen:
                urls[url]=None
                seen.add(key)
            if len(urls)>=15:break
    return tuple(urls)[:15]


def parse(platform,subject,body):
    if platform=='Wellfound':return wellfound.parse(subject,body)
    if not platform or len(subject)>1000:return None
    if platform=='LinkedIn':
        # "Applied AI Engineer" is a title in these digests.
        if wellfound._OTHER.search(re.sub(r'(?i)\bapplied (?:ai|science|ml|machine learning)\b','',subject)):return None
        if not (wellfound._ALERT.search(subject) or re.search(r'(?im)^\s*view job:',body)):return None
        return wellfound.Alert((),_postings(platform,body))
    alert=wellfound.parse(subject,body)
    if alert:return wellfound.Alert(alert.companies,_postings(platform,body))
    return None


_ALERT_LOCATION = re.compile(
    r"(?:United States|Remote(?: \(United States\))?|Canada|United Kingdom|"
    r"[\w.'’ -]{2,65}(?: Area| Region|, (?:[A-Z]{2}|[A-Z][\w.'’ -]{2,35})(?:, United States)?))"
    r"(?: \((?:Hybrid|Remote|On-site)\))?")


def linkedin_fields(msg, source, title, company):
    """Fill gaps from one exact card. A repeated title elsewhere is not evidence."""
    if not title or not source or provider(msg['sender']) != 'LinkedIn':
        return {}
    cards = []
    lines = []
    for raw in wellfound._bounded(msg['body']).splitlines():
        line = raw.strip()
        link = re.fullmatch(r'View job(?::\s*(https://\S+)|:?\s+\((https://\S+)\))', line, re.I)
        if link and (link[1] or link[2]) == source:
            cards.append(lines)
        if link or re.fullmatch('-{4,}', line):
            lines = []
        elif line:
            lines.append(line)
    # Plain and HTML alternatives may render the very same link twice.
    fields = [_card_fields(lines, title, company) for lines in cards]
    return fields[0] if fields and all(item == fields[0] for item in fields) else {}


def _card_fields(lines, title, company):
    hits = [index for index, value in enumerate(lines) if value.casefold() == title.casefold()]
    if len(hits) != 1 or len(lines) < hits[0] + 3:
        return {}
    employer, place, *badges = lines[hits[0]+1:]
    if not re.fullmatch(r"[\w &.,'’()+-]{2,80}", employer):
        return {}
    if company and company.casefold() != employer.casefold():
        return {}
    fields = {'company': employer}
    if _ALERT_LOCATION.fullmatch(place):
        fields['location'] = place
    dates = [m[1] for line in badges if (m := re.fullmatch(
        r'Posted (?:on )?(\d{4}-\d{2}-\d{2})', line, re.I))]
    if len(dates) == 1:
        try:
            fields['posted_at'] = date.fromisoformat(dates[0]).isoformat()
        except ValueError:
            pass
    return fields


def _history(c,*,repair=False):
    """One bounded retry budget per posting across messages and tracking IDs."""
    blocked=set()
    attempts=Counter()
    for run in c.execute("""SELECT payload,state,attempts,error FROM run WHERE kind='import'
                          AND state IN ('queued','running','waiting','failed','done','cancelled')
                          AND (state IN ('queued','running','waiting') OR
                              (created_at>=? AND (state='failed' OR ?)))""",(now()-14*86400,repair)):
        payload=json.loads(run['payload'])
        try:key=payload.get('posting_key') or discovery.job_key(payload.get('url',''))
        except ValueError:continue
        attempts[key]+=max(1,run['attempts'])
        if (payload.get('alert_revision') or run['state']!='failed' or
            'did not expose a reliable title' not in (run['error'] or '') or attempts[key]>=3):
            blocked.add(key)
    return blocked,attempts


def stage_links(store,msg,links,*,history=None,apply=True):
    """One pending import per posting across tracking URLs, legacy payloads and messages."""
    if not links:return set()
    replay=history is not None
    if not replay:
        with store.connect() as c:history=_history(c)
    blocked,attempts=history
    seen=set()
    for url in links:
        if not url or url not in msg['body'] or wellfound.host(url):continue
        try:
            target=posting_url(url)
            kind,locator=discovery.source_from_url(target)
            key=discovery.job_key(target)
        except ValueError:continue
        if key in seen or saic_review.identity(locator):continue
        if store.one("SELECT 1 FROM source WHERE kind=? AND lower(locator)=lower(?) AND enabled=0",(kind,locator)):
            continue
        if key in blocked:continue
        seen.add(key)
        blocked.add(key)
        if apply:
            payload={'url':url,'message_id':msg['id'],'posting_key':key,'alert_revision':2}
            if attempts[key]:payload['previous_attempts']=attempts[key]
            # Old repair work must not displace new alerts during a short search.
            store.enqueue('import',payload=payload,priority=20 if replay else 10)
        if len(seen)>=15:break
    return seen


def record(store,msg,alert,platform='Wellfound'):
    leads={}
    for raw in alert.companies:
        name=company_boards.company_name(raw)
        key=company_boards.normalized(name)
        if key and key not in ('wellfound','angellist','handshake','linkedin') and not saic_review.identity(name):
            leads.setdefault(key,name)
    seen=stage_links(store,msg,alert.postings)
    details=json.loads(msg['details'])
    summary=f'{platform} alert · {len(seen)} postings · {len(leads)} companies'
    if not seen and not leads:
        summary=(f'{platform} alert saved. No new eligible posting links.' if alert.postings else
                 f'{platform} alert saved. No verified employer name or supported posting link found.')
    details.update(category='job_alert',summary=summary,companies=list(leads.values()),posting_keys=sorted(seen))
    with store.connect(True) as db:
        for key,name in leads.items():
            origin='https://joinhandshake.com/' if platform=='Handshake' else 'https://wellfound.com/jobs'
            db.execute("""INSERT OR IGNORE INTO company_lead(id,name,source,url,details,state,created_at)
                          VALUES(?,?,?,?,?,'new',?)""",
                       (platform.lower()+':'+key,name,platform,origin,dump({'message_id':msg['id']}),msg['received_at']))
        db.execute("UPDATE message SET processed=1,category='job_alert',details=? WHERE id=?",
                   (dump(details),msg['id']))
        db.execute("UPDATE task SET state='done',resolved_at=?,updated_at=? WHERE dedup_key=? AND state='open'",
                   (now(),now(),'mail_unclassified:'+msg['id']))


def from_classification(msg,result,platform='Wellfound'):
    # Require a visible verbatim employer name. Neither model-generated links nor
    # names hidden in tracking URLs are evidence of a company.
    visible=re.sub(r'https?://\S+',' ',msg['subject']+'\n'+msg['body'])
    names=tuple(name for name in result.get('alert_employers',[])[:15]
                if re.fullmatch(r"[\w &.'()+-]{2,80}",name) and
                re.search(r'(?<!\w)'+re.escape(name)+r'(?!\w)',visible))
    return wellfound.Alert(names,_postings(platform,msg['body']))


def restage_recent(store,*,apply=False):
    """Explicit repair only. Preview by default, never restart a session or reset a failed run."""
    from .job_import import existing_job

    cutoff=now()-14*86400
    with store.connect() as c:history=_history(c,repair=True)
    blocked,_=history
    counts=Counter()
    for msg in store.rows("""SELECT id,sender,subject,body,category FROM message WHERE received_at>=?
                            AND job_id IS NULL AND (category='job_alert' OR
                                (sender LIKE '%joinhandshake.com%' AND category='other'))
                            ORDER BY received_at DESC""",(cutoff,)):
        platform=provider(msg['sender'])
        if platform not in ('LinkedIn','Handshake'):continue
        if msg['category']!='job_alert' and not parse(platform,msg['subject'],msg['body']):continue
        links=[]
        for url in _postings(platform,msg['body']):
            key=discovery.job_key(url)
            if key in blocked or existing_job(store,url):continue
            links.append(url)
        staged=stage_links(store,msg,links,history=history,apply=apply)
        if staged:counts[platform]+=len(staged)
    return dict(counts)

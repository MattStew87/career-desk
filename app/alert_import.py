"""Route Wellfound mail to ordinary session inputs. No requests to the directory."""
import json
import re

from . import company_boards, discovery, saic_review, wellfound
from .store import dump, now


def record(store, msg, alert):
    """Stage only employer-hosted links and company names. Preserve the original message."""
    leads={}
    for raw in alert.companies:
        name=company_boards.company_name(raw)
        key=company_boards.normalized(name)
        if key and key not in ('wellfound','angellist') and not saic_review.identity(name):
            leads.setdefault(key,name)
    pending={row['key'] for row in store.rows("""SELECT json_extract(payload,'$.posting_key') AS key
        FROM run WHERE kind='import' AND state IN ('queued','running','waiting')""")} if alert.postings else set()
    seen=set()
    for url in alert.postings:
        kind,locator=discovery.source_from_url(url)
        key=discovery.job_key(url)
        if key in seen or saic_review.identity(locator):continue
        if store.one("SELECT 1 FROM source WHERE kind=? AND lower(locator)=lower(?) AND enabled=0",(kind,locator)):
            continue
        seen.add(key)
        if key not in pending:
            store.enqueue('import',payload={'url':url,'message_id':msg['id'],'posting_key':key})
    details=json.loads(msg['details'])
    summary=f'Wellfound alert · {len(seen)} employer postings · {len(leads)} companies'
    if not seen and not leads:
        summary='Wellfound alert saved. No verified employer name or supported posting link found.'
    details.update(category='job_alert',summary=summary,companies=list(leads.values()),posting_keys=sorted(seen))
    with store.connect(True) as db:
        for key,name in leads.items():
            db.execute("""INSERT OR IGNORE INTO company_lead(id,name,source,url,details,state,created_at)
                          VALUES(?,?,'Wellfound','https://wellfound.com/jobs',?,'new',?)""",
                       ('wellfound:'+key,name,dump({'message_id':msg['id']}),msg['received_at']))
        db.execute("UPDATE message SET processed=1,category='job_alert',details=? WHERE id=?",
                   (dump(details),msg['id']))
        db.execute("UPDATE task SET state='done',resolved_at=?,updated_at=? WHERE dedup_key=? AND state='open'",
                   (now(),now(),'mail_unclassified:'+msg['id']))


def from_classification(msg,result):
    # Require a visible verbatim employer name. Neither model-generated links nor
    # names hidden in tracking URLs are evidence of a company.
    visible=re.sub(r'https?://\S+',' ',msg['subject']+'\n'+msg['body'])
    names=tuple(name for name in result.get('alert_employers',[])[:15]
                if re.fullmatch(r"[\w &.'()+-]{2,80}",name) and
                re.search(r'(?<!\w)'+re.escape(name)+r'(?!\w)',visible))
    return wellfound.Alert(names,wellfound.safe_postings(msg['body']))

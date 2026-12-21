"""User-selected reuse across equivalent open questions. No model-based fan-out."""
import json
import re
from .rules import needs_review


def identity(details):
    q=details.get('question','').strip().casefold()
    if not q or details.get('answer_submission') or needs_review(q):return None
    if re.search(r'\b(this (role|position|job)|these|above|below|referral|notice|terms|permission|disclosure|certify|attest|privacy|background check|signature|compensation|salary|relocat\w*|visa|sponsor\w*|authorized|travel|hybrid|office)\b',q):return None
    q=re.sub(r'\s+',' ',q).rstrip('?. ')
    if q.startswith('are you a close relative of a government official ('):
        q=q.replace('(i.e., ','(').replace(', or in-law)',', in-law)')
    return q,tuple(details.get('options',[])),bool(details.get('multiple'))


def peers(store,tid):
    rows=store.rows("""SELECT t.id,t.details,j.company,j.title,j.location FROM task t
        JOIN job j ON j.id=t.job_id WHERE t.kind='browser' AND t.state='open'
        AND j.status='needs_you' AND j.archived=0 AND j.submission_state='none'
        AND NOT EXISTS (SELECT 1 FROM task x WHERE x.job_id=j.id AND x.id<>t.id
        AND x.state='open' AND x.kind IN ('browser','review','submission_uncertain','resume_review'))
        ORDER BY t.created_at""")
    base=next((r for r in rows if r['id']==tid),None)
    if not base or not base['company']:return []
    details=json.loads(base['details'])
    details.pop('answer_submission',None)
    key=identity(details)
    if not key:return []
    return [dict(id=r['id'],title=r['title'],location=r['location'],company=r['company'])
            for r in rows if r['id']!=tid and r['company']==base['company'] and identity(json.loads(r['details']))==key]

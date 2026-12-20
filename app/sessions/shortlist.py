"""The requested picks outlive each narrowly authorized worker run."""

from ..store import now, uid
from ..workflow import GROUP_SQL

LATEST = "SELECT * FROM daily_batch ORDER BY started DESC,rowid DESC LIMIT 1"
ALLOWS_NEXT = {'networking_hold','unconfirmed','applied','rejected','skipped'}


def current(c):
    """Find the last search, including empty searches, across any continuations."""
    request=c.execute("""SELECT b.* FROM daily_batch b
        WHERE b.id IN (SELECT json_extract(payload,'$.batch') FROM run
                       WHERE job_id IS NULL AND kind='scan')
        OR EXISTS (SELECT 1 FROM batch_item i WHERE i.batch_id=b.id AND i.position IS NOT NULL)
        ORDER BY b.started DESC,b.rowid DESC LIMIT 1""").fetchone()
    if not request:
        return None,[]
    rows=c.execute(f"""SELECT j.id,j.company,j.title,j.location,j.url,j.posted_at,j.created_at,j.status,
        j.salary_min,j.salary_max,j.salary_period,j.currency,j.archived,j.applied_at,
        json_extract(j.fit,'$.score') score,json_extract(j.fit,'$.summary') summary,
        i.position,i.bonus,i.date_source,i.approved,
        {GROUP_SQL} stage,j.submission_state,
        EXISTS(SELECT 1 FROM networking_job n WHERE n.job_id=j.id AND n.state='blocked') research_blocked,
        EXISTS(SELECT 1 FROM event e WHERE e.job_id=j.id AND e.kind='submitting' AND e.created_at>=?) attempted,
        (SELECT e.kind FROM event e WHERE e.job_id=j.id AND e.created_at>=?
         AND e.kind IN ('submitting','submission_prevented','submission_rejected')
         ORDER BY e.created_at DESC,e.rowid DESC LIMIT 1) last_submission
        FROM batch_item i JOIN job j ON i.job_id=j.id WHERE i.batch_id=?
        AND i.position IS NOT NULL ORDER BY i.position,j.id""",
        (request['started'],request['started'],request['id']))
    items=list(map(dict,rows))
    for item in items:
        # Older versions left unchecked picks archived when closing the shortlist.
        if (request['state']!='review' and not item['approved'] and item['archived'] and item['applied_at'] is None
                and item['stage'] in ('ready','review') and item['submission_state']=='none'):
            item['stage']='skipped'
        item['blocks_next']=item['stage'] not in ALLOWS_NEXT
        item['research_blocked']=item['stage']=='finding_contacts' and bool(item['research_blocked'])
    return request,items


def skip_unselected(c,bid):
    stamp=now()
    rows=c.execute(f"""UPDATE job AS j SET archived=0,status='skipped',updated_at=?
        WHERE id IN (SELECT job_id FROM batch_item WHERE batch_id=?
                     AND position IS NOT NULL AND approved=0)
        AND archived=1 AND submission_state='none' AND applied_at IS NULL
        AND ({GROUP_SQL}) IN ('ready','review') RETURNING id""",(stamp,bid)).fetchall()
    c.executemany("INSERT INTO event VALUES(?,?, 'skipped','Skipped during shortlist review','{}',?)",
                  [(uid(),row['id'],stamp) for row in rows])

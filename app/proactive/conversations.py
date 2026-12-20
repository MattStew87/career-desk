"""A shared conversation timeline. Recording outreach never sends it or changes a job."""
import json
import re
from collections import defaultdict
from datetime import datetime, timedelta
from email.utils import getaddresses
from zoneinfo import ZoneInfo

from ..store import now

STAGE_SQL = """CASE p.status
      WHEN 'to_contact' THEN CASE WHEN e.status='skipped' THEN 'skipped' ELSE 'ready' END
      WHEN 'conversation' THEN CASE WHEN e.status='completed' THEN 'completed' ELSE 'scheduled' END
      WHEN 'referral' THEN 'opportunity'
      ELSE p.status END"""
LAST_EVENT_JOIN = """LEFT JOIN network_event e ON e.id=(SELECT id FROM network_event
      WHERE person_id=p.id AND channel!='gmail' ORDER BY id DESC LIMIT 1)"""

DUE_SQL = """CASE WHEN p.status='contacted' AND e.status='contacted'
         THEN e.created_at+86400*coalesce((SELECT json_extract(value,'$.reminder_days')
              FROM setting WHERE key='networking_settings'),7) END"""

SCHEMA = """
CREATE TABLE IF NOT EXISTS network_event(
 id INTEGER PRIMARY KEY, person_id TEXT NOT NULL REFERENCES person(id),
 channel TEXT NOT NULL, status TEXT NOT NULL, method TEXT NOT NULL DEFAULT '',
 message TEXT NOT NULL DEFAULT '', subject TEXT NOT NULL DEFAULT '', address TEXT NOT NULL DEFAULT '',
 message_id TEXT UNIQUE REFERENCES message(id), created_at REAL NOT NULL);
CREATE INDEX IF NOT EXISTS network_outcomes ON network_event(person_id,channel,status,method);
CREATE INDEX IF NOT EXISTS network_timeline ON network_event(person_id,created_at DESC);
CREATE INDEX IF NOT EXISTS network_progress ON network_event(person_id,id DESC) WHERE channel!='gmail';
CREATE UNIQUE INDEX IF NOT EXISTS network_sent ON network_event(person_id,status)
 WHERE status IN ('contacted','followed_up');
CREATE INDEX IF NOT EXISTS network_recipients ON network_event(address,created_at) WHERE address!='';
CREATE INDEX IF NOT EXISTS network_week ON network_event(created_at)
 WHERE channel='networking' AND status IN ('contacted','followed_up');
"""

STATUS_VIEW = f"""CREATE VIEW network_status AS
 SELECT p.id AS person_id,k.replaced_by,
    {STAGE_SQL} AS status,
    {DUE_SQL} AS due_at,
    (SELECT max(created_at) FROM network_event
      WHERE person_id=p.id AND status IN ('contacted','followed_up')) AS last_contact_at
 FROM network_pick k JOIN person p ON p.id=k.person_id
 {LAST_EVENT_JOIN}"""

JOB_STAGE = {'ready':'to_contact', 'contacted':'contacted', 'replied':'replied',
             'scheduled':'conversation', 'completed':'conversation', 'opportunity':'referral',
             'closed':'closed', 'followed_up':'contacted'}
NETWORK_STAGE = {'to_contact':'ready','conversation':'scheduled','referral':'opportunity'}
METHODS = {'email', 'direct', 'connect', 'premium'}


def record(db, pid, status, method='', message='', subject='', *, channel='networking'):
    """Caller owns the write transaction. Both tabs update the same person and history."""
    if not all(isinstance(v,str) and len(v)<=10000 for v in (status,method,message,subject)):
        raise ValueError('Use text of up to 10,000 characters.')
    if channel == 'job':
        person = db.execute(f"""SELECT p.status, {STAGE_SQL} AS stage, {DUE_SQL} AS due_at FROM person p
                               {LAST_EVENT_JOIN} WHERE p.id=?""", (pid,)).fetchone()
        if not person:
            raise ValueError('Choose an existing contact.')
        if status == person['status']:
            return
        status = NETWORK_STAGE.get(status,status)
        current = person['stage']
        due_at = person['due_at']
    else:
        pick = db.execute("""SELECT k.*,s.status,s.due_at FROM network_pick k
                             JOIN network_status s USING(person_id) WHERE k.person_id=?""", (pid,)).fetchone()
        if not pick:
            raise ValueError('Choose an existing contact.')
        current = pick['status']
        due_at = pick['due_at']
    if status == current:
        return
    if status not in JOB_STAGE and status != 'skipped':
        raise ValueError('Unknown conversation stage.')
    if status == 'skipped' and current != 'ready':
        raise ValueError('Only untouched contacts can be skipped.')
    if status == 'ready' and current != 'skipped':
        raise ValueError('A previous conversation cannot be marked as new.')
    if status == 'contacted' and current not in ('ready','skipped'):
        raise ValueError('This person has already been contacted.')
    if status == 'followed_up' and (due_at is None or due_at > now()):
        raise ValueError('There is no pending follow-up.')

    address = ''
    if channel == 'networking' and status in ('contacted','followed_up'):
        method = method or pick['method']
        if method not in METHODS:
            raise ValueError('Choose how you reached out.')
        if method == 'email':
            email = db.execute("SELECT address FROM contact_email WHERE person_id=? AND state='found'",(pid,)).fetchone()
            if not email or not email['address']:
                raise ValueError('No work address is recorded for this contact.')
            address = email['address'].lower()
            subject = subject or pick['subject']
        else:
            subject = ''
        draft = 'followup' if status == 'followed_up' else 'linkedin' if method == 'connect' else 'initial'
        message = message or pick[draft]
        if not message.strip():
            raise ValueError('Record the message you used.')
    elif status not in ('contacted','followed_up'):
        method = message = subject = ''

    stamp = now()
    db.execute("""INSERT INTO network_event(person_id,channel,status,method,message,subject,address,created_at)
                  VALUES(?,?,?,?,?,?,?,?)""",(pid,channel,status,method,message,subject,address,stamp))
    if status != 'skipped':
        db.execute("UPDATE person SET status=?,updated_at=? WHERE id=?", (JOB_STAGE[status],stamp,pid))


def history(store,pid):
    return store.rows("""SELECT e.status,e.method,e.subject,e.created_at,e.channel,
                          coalesce(substr(m.body,1,6000),e.message) AS message
                          FROM network_event e LEFT JOIN message m ON m.id=e.message_id
                          WHERE e.person_id=? ORDER BY e.created_at DESC,e.id DESC""",(pid,))


def _topic(subject):
    return ' '.join(re.sub(r'^(?:\s*re\s*:\s*)+', '', subject, flags=re.I).casefold().split())


def match_reply(db, mid, headers, stamp):
    """Only attribute human replies to one known recipient of a recorded email."""
    subject = headers.get('subject','')
    if (not (headers.get('in-reply-to') or re.match(r'\s*re\s*:',subject,re.I))
            or not _topic(subject) or re.search(r'\b(?:dmarc|dkim)=fail\b',headers.get('authentication-results',''),re.I)
            or headers.get('auto-submitted','no').lower() != 'no'
            or headers.get('precedence','').lower() in ('bulk','list','junk')
            or any(k in headers for k in ('list-id','list-unsubscribe','x-autoreply','x-autorespond'))
            or re.search(r'out of (?:the )?office|auto(?:matic)?[ -]?(?:reply|response)|vacation reply|delivery status notification', subject,re.I)):
        return
    senders = getaddresses([headers.get('from','')])
    if len(senders) != 1:
        return
    sender = senders[0][1].lower()
    rows = db.execute("""SELECT person_id,subject FROM network_event
                         WHERE address!='' AND address=? AND created_at<=?""",(sender,stamp)).fetchall()
    if len({r['person_id'] for r in rows}) != 1 or not any(_topic(r['subject']) == _topic(subject) for r in rows):
        return
    pid = rows[0]['person_id']
    if db.execute("""SELECT 1 FROM contact_email WHERE state='found' AND lower(address)=? AND person_id<>?""",
                  (sender,pid)).fetchone():
        return
    inserted = db.execute("""INSERT INTO network_event(person_id,channel,status,method,subject,message_id,created_at)
                             VALUES(?,'gmail','replied','email',?,?,?) ON CONFLICT(message_id) DO NOTHING""",
                          (pid,subject,mid,stamp))
    if inserted.rowcount:
        db.execute("""UPDATE person SET status='replied',updated_at=max(updated_at,?)
                      WHERE id=? AND status='contacted'""",(stamp,pid))


def analytics(store):
    """One weekly count of messages. Outcomes and rates count distinct contacts over time."""
    today = datetime.fromtimestamp(now(), ZoneInfo('America/New_York'))
    monday = (today-timedelta(days=today.weekday())).replace(hour=0,minute=0,second=0,microsecond=0)
    result = store.one("""SELECT
        (SELECT count(*) FROM network_event WHERE channel='networking' AND status IN ('contacted','followed_up')
          AND created_at>=? AND created_at<?) weekly,
        count(*) FILTER (WHERE status='ready') ready,
        count(*) FILTER (WHERE status='skipped' AND replaced_by IS NULL) replenish,
        count(*) FILTER (WHERE due_at<=?) due,
        count(*) FILTER (WHERE status NOT IN ('closed','skipped')) active
        FROM network_status""",
        (monday.timestamp(),(monday+timedelta(days=7)).timestamp(),now()))
    rows = store.rows("""WITH outcomes AS (
          SELECT person_id,
            coalesce(max(CASE WHEN status='contacted' THEN nullif(method,'') END),
                     CASE WHEN max(status IN ('contacted','replied','scheduled','completed','opportunity'))
                          THEN 'Unspecified' END) method,
            max(status IN ('replied','scheduled','completed','opportunity')) replied,
            max(status IN ('scheduled','completed')) conversations,
            max(status='completed') completed, max(status='opportunity') opportunities
          FROM network_event GROUP BY person_id
        )
        SELECT min(9,k.score/10)*10 AS floor,k.affiliations,k.category,o.method,count(*) AS total,
          sum(o.replied) replied,sum(o.conversations) conversations,
          sum(o.completed) completed,sum(o.opportunities) opportunities
        FROM outcomes o JOIN network_pick k ON k.person_id=o.person_id
        GROUP BY floor,k.affiliations,k.category,o.method""")
    stats = {dim:defaultdict(lambda:[0,0]) for dim in ('affiliation','category','method','score')}
    for key in ('contacted','replied','conversations','completed','opportunities'):
        result[key] = 0
    for row in rows:
        for key in ('conversations','completed','opportunities'):
            result[key] += row[key]
        if not row['method']:
            continue
        result['contacted'] += row['total']
        result['replied'] += row['replied']
        floor = row['floor']
        labels = {'affiliation':set(json.loads(row['affiliations'])) or {'None recorded'},
                  'category':[row['category']], 'method':[row['method']],
                  'score':[f'{floor}–{100 if floor == 90 else floor+9}']}
        for key,values in labels.items():
            for value in values:
                counts = stats[key][value]
                counts[0] += row['total']
                counts[1] += row['replied']
    result['response_rate'] = round(100*result['replied']/max(result['contacted'],1),1)
    result['breakdown'] = {key:[dict(label=label,total=n,replied=r) for label,(n,r) in sorted(groups.items())]
                           for key,groups in stats.items()}
    result['recommendation'] = ''
    groups = [(r/n, label, n, r) for label,(n,r) in stats['category'].items() if n >= 10]
    if len(groups) >= 2 and max(groups)[0] > min(groups)[0]:
        _,label,n,r = max(groups)
        result['recommendation'] = f'{r} of {n} people in {label} responded. Consider more conversations in this area.'
    return result

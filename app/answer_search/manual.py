"""On-demand help for a form the user is completing outside Career Desk."""
import asyncio
import json
import re

from .. import answers, compensation, knowledge
from ..profile import Profile
from ..store import dump, now, uid
from ..workflow import GROUP_SQL
from .ranking import tags
from .rules import direct


REPORTED = """EXISTS(SELECT 1 FROM event e WHERE e.job_id=j.id AND e.kind='submitting'
              AND json_extract(e.details,'$.manual')=1)"""


def reported(store, jid):
    return bool(store.one(f"SELECT {REPORTED} AS manual FROM job j WHERE id=?", (jid,))['manual'])


def eligible(c, jid):
    """Attachments and answer edits remain available when a receipt arrives first."""
    row = c.execute(f"""SELECT j.answers, j.submission_state, {GROUP_SQL} AS stage, {REPORTED} AS manual
        FROM job j WHERE j.id=? AND j.archived=0 AND NOT EXISTS
        (SELECT 1 FROM run WHERE job_id=j.id AND kind='apply' AND state IN ('queued','running'))""", (jid,)).fetchone()
    if not row or not (row['stage']=='applied'
                       or row['stage']=='agent_issue' and row['submission_state']=='none'
                       or row['stage']=='unconfirmed' and row['manual'] and row['submission_state']=='pending'):
        raise ValueError('This application is no longer available for edits. Refresh and try again.')
    return json.loads(row['answers'])


async def handle(store, ai, job, action, body):
    jid = job['id']
    question = str(body.get('question') or '').strip().rstrip('*').strip()
    key = answers.question_key(question)
    if not key or len(question)>1000:
        raise ValueError('Enter one question of up to 1,000 characters.')
    if re.search(r'\b(password|passcode|one.time code|verification code|ssn|social security number)\b', key):
        raise ValueError('Keep credentials, verification codes and identity numbers out of saved answers.')
    writing = action=='record-answer'
    with store.connect(writing) as c:
        current = eligible(c, jid)
        prior = next((v['value'] for q,v in answers.display_answers(current).items()
                      if answers.question_key(q)==key), None)
        if writing:
            value = str(body.get('answer') or '').strip()
            if not value or len(value)>10000:
                raise ValueError('Enter the answer you used, up to 10,000 characters.')
            if prior is not None and prior!=body.get('previous'):
                raise ValueError('Review the existing answer before replacing it.')
            stamp = now()
            updated = answers.record(current, question, value, ['manual'], stamp)
            c.execute('UPDATE job SET answers=?,updated_at=? WHERE id=?', (dump(updated),stamp,jid))
            c.execute('INSERT INTO event VALUES(?,?,?,?,?,?)',
                      (uid(),jid,'manual_answer','Recorded answer for this application',
                       dump({'question':question,'previous':prior}),stamp))
            return {'ok':True}
    if prior is not None:
        return {'answer':prior,'source':'This application','recorded':True}
    if 'consent' in tags(question) or re.search(r'\b(sign|signature|attest|certify)\b',key):
        return {'answer':'','source':'This decision needs your review.'}
    if compensation.PAY_QUESTION.search(question):
        value=compensation.form_answer(question,job,Profile(**store.get('profile',{})))
        return {'answer':value or '', 'source':'Salary preference' if value else 'Check the pay question and units before answering.'}
    rows = store.rows("""SELECT a.question,a.answer FROM answer a LEFT JOIN answer_review r
        ON r.answer_id=a.id WHERE coalesce(r.state,'ready')='ready' ORDER BY a.updated_at DESC""")
    rule = direct(question,job['company'],store.get('profile',{}),rows)
    if rule:
        return {'answer':rule['answer'],'source':'Saved preference'}
    facts = await asyncio.to_thread(knowledge.search,store,question,limit=14,max_chars=6500,application_answers=current)
    context = {k:job[k] for k in ('company','title','location')}
    result = await knowledge.supported_answer(store,ai,jid,question,dict(context,options=[]),facts) if facts['evidence'] else None
    if not result:
        return {'answer':'','source':'No supported answer found. Add the missing detail below.'}
    return {'answer':result['answer'],'source':'Suggested draft · Review before using'}

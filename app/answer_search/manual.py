"""On-demand help for a form the user is completing outside Career Desk."""
import asyncio
import json
import re

from .. import answers, compensation, knowledge
from ..profile import Profile
from ..store import dump, now, uid
from ..workflow import GROUP_SQL
from .rules import direct, needs_review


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


def pasted_question(raw):
    """Workday can repeat the field label where the dropdown choices would be."""
    parts=re.split(r'(?im)^[ \t]*(?:options|choices|answer choices)[ \t]*:?[ \t]*\r?$',raw,maxsplit=1)
    label=parts[0].strip().rstrip('*').strip()
    lines=[line.strip().rstrip('*').strip() for line in label.splitlines() if line.strip()]
    if len(lines)==2 and lines[0]==lines[1]:
        label=lines[0]
    choices=[]
    if len(parts)==2:
        for line in parts[1].splitlines():
            value=line.strip().removeprefix('•').strip()
            if not value or answers.question_key(value)==answers.question_key(label):continue
            if value.casefold() in ('select one','select an option','please select','choose an option'):continue
            if value not in choices:choices.append(value)
    return label,choices


def suggestion(value,source,options):
    if options and value not in options:
        matches=[v for v in options if v.casefold()==value.strip().casefold()]
        if len(matches)!=1:
            return {'answer':'','source':'I couldn’t match the evidence to a listed choice. Check the dropdown options.'}
        value=matches[0]
    return {'answer':value,'source':source}


async def handle(store, ai, job, action, body):
    jid = job['id']
    raw=str(body.get('question') or '').strip()
    question,options=pasted_question(raw)
    key = answers.question_key(question)
    if not key or len(raw)>1000:
        raise ValueError('Enter one question of up to 1,000 characters.')
    if re.search(r'\b(password|passcode|one.time code|verification code|ssn|social security number)\b', answers.question_key(raw)):
        raise ValueError('Keep credentials, verification codes and identity numbers out of saved answers.')
    writing = action=='record-answer'
    with store.connect(writing) as c:
        current = eligible(c, jid)
        # Older manual records may include the entire pasted list in their key.
        matches=[(q,v) for q,v in answers.display_answers(current).items()
                 if answers.question_key(pasted_question(q)[0])==key]
        if len(matches)>1:
            matches=[pair for pair in matches if answers.question_key(pair[0])==answers.question_key(raw)]
            if len(matches)!=1:
                raise ValueError('Multiple saved answers match. Edit the specific entry in Recorded answers.')
            question=matches[0][0]
        old_label,entry=matches[0] if matches else (question,{})
        prior=entry.get('value')
        if writing:
            value = str(body.get('answer') or '').strip()
            if not value or len(value)>10000:
                raise ValueError('Enter the answer you used, up to 10,000 characters.')
            if prior is not None and prior!=body.get('previous'):
                raise ValueError('Review the existing answer before replacing it.')
            stamp = now()
            if old_label!=question:
                current=answers.current_answers(current)
                current.pop(old_label,None)
            updated = answers.record(current, question, value, ['manual'], stamp)
            c.execute('UPDATE job SET answers=?,updated_at=? WHERE id=?', (dump(updated),stamp,jid))
            c.execute('INSERT INTO event VALUES(?,?,?,?,?,?)',
                      (uid(),jid,'manual_answer','Recorded answer for this application',
                       dump({'question':question,'previous':prior}),stamp))
            return {'ok':True}
    bank = knowledge.AnswerBank(store)
    if needs_review(question) or key in bank.conflicts or not bank.sources_current(
            entry.get('sources'), value=prior, at=entry.get('at')):
        return {'answer':'','source':'This decision needs your review.',
                **({'recorded':True,'previous':prior} if prior is not None else {})}
    if prior is not None:
        saved=suggestion(prior,'This application',options)
        if not saved['answer']:
            saved['source']=f'Saved answer “{prior}” doesn’t match these choices. Review before replacing.'
        return {**saved,'recorded':True,'previous':prior}
    if compensation.PAY_QUESTION.search(question):
        value=compensation.form_answer(question,job,Profile(**store.get('profile',{})))
        return suggestion(value,'Salary preference',options) if value else {'answer':'','source':'Check the pay question and units before answering.'}
    rule = direct(question,job['company'],store.get('profile',{}),bank.by_id.values())
    if rule:
        return suggestion(rule['answer'],'Saved preference',options)
    query=question
    if re.search(r'\b(education(?:al)?|degrees?|graduat(?:ed|ion)|coursework)\b',key):
        query+=' education bachelor degree graduation'
    if 'how much notice' in key:
        query+=' notice period available to start'
    facts = await asyncio.to_thread(knowledge.search,store,query,limit=14,max_chars=6500,application_answers=current,bank=bank)
    if not facts['evidence']:
        return {'answer':'','source':'No matching résumé or saved answer surfaced. Add the relevant detail to the question.'}
    context = dict(knowledge.job_context(job,max_chars=6000),options=options)
    result = await knowledge.supported_answer(store,ai,jid,question,context,facts,preview=True,bank=bank)
    if not result:
        return {'answer':'','source':'I couldn’t verify the draft against your records. Check the question and any choices.'}
    if not result['answerable']:
        return {'answer':'','source':result['missing_detail']}
    return suggestion(result['answer'],'Suggested draft · Review before using',options)

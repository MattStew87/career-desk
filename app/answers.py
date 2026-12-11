"""Current form answers, without duplicate labels from repeated browser actions."""
import re
import unicodedata


def save_clean(store,question,answer,*,source='user',note='',sources=None):
    """Only call with a polished free-text answer or an exact selected option."""
    from .store import uid,now,dump
    with store.connect(True) as con:
        old=con.execute('SELECT * FROM answer WHERE question=?',(question,)).fetchone()
        if old:
            review=con.execute('SELECT note,sources FROM answer_review WHERE answer_id=?',(old['id'],)).fetchone()
            if review and review['note'].startswith('Duplicate of saved answer '):
                canonical=con.execute('SELECT * FROM answer WHERE id=?',(review['note'].removeprefix('Duplicate of saved answer '),)).fetchone()
                if canonical:old=canonical;question=canonical['question']
        aid=old['id'] if old else uid()
        if old and old['answer']!=answer:
            con.execute('INSERT INTO answer_revision VALUES(?,?,?,?,?,?)',(uid(),aid,question,old['answer'],'Replaced by cleaned active answer',now()))
        con.execute('INSERT INTO answer VALUES(?,?,?,?,?) ON CONFLICT(question) DO UPDATE SET answer=excluded.answer,source=excluded.source,updated_at=excluded.updated_at',(aid,question,answer,source,now()))
        con.execute("INSERT OR REPLACE INTO answer_review VALUES(?,'ready',?,?)",(aid,note,dump(sources or [])))
    consolidate(store)
    review=store.one('SELECT note FROM answer_review WHERE answer_id=?',(aid,))
    return review['note'].removeprefix('Duplicate of saved answer ') if review and review['note'].startswith('Duplicate of saved answer ') else aid


def question_key(question):
    text=unicodedata.normalize('NFKC',question).casefold()
    text=re.sub(r'\s*\(?required\)?\s*$', '',text)
    return ' '.join(re.findall(r'\w+',text))


def current_answers(answers):
    # New records identify the actual employer control. Older records can only
    # be merged conservatively by punctuation/case/required-marker variations.
    groups=[]
    for question,answer in answers.items():
        key=question_key(question);field=answer.get('field_key')
        group=next((g for g in groups if key in g['keys'] or field and field in g['fields']),None)
        if group is None:
            group={'keys':set(),'fields':set(),'question':question,'answer':answer};groups.append(group)
        group['keys'].add(key)
        if field:group['fields'].add(field)
        if (answer.get('at') or 0)>=(group['answer'].get('at') or 0):group.update(question=question,answer=answer)
    return {re.sub(r'\s*\*+\s*$', '',g['question']).strip():g['answer'] for g in groups}


def display_answers(answers):
    """Readable current answers; original field actions remain in stored history."""
    result={};checkboxes={}
    for question,answer in current_answers(answers).items():
        if question_key(question) in ('yes','no','true','false'):
            continue  # Old unlabeled button actions cannot identify a question.
        match=re.match(r'^(.*?)\s*\*?:\s+([^:]+)$',question)
        if match and '[]' in answer.get('field_key','') and str(answer.get('value')).lower() in ('yes','no','true','false'):
            parent,choice=match.groups();parent=parent.strip().rstrip('*').strip()
            checkboxes.setdefault(parent,[]).append((choice,answer));continue
        # Legacy planner labels sometimes shortened the employer's question.
        # Merge only equal answers with the same primary question, or a long
        # truncated label. Different actual control IDs are always distinct.
        def primary(q):
            q=question_key(q.split('?')[0])
            return re.sub(r'^(?:please share your |please describe |what (?:is|was) your )','',q)
        alias=None
        for old,prior in result.items():
            if answer.get('field_key') and prior.get('field_key') and answer['field_key']!=prior['field_key']:continue
            a,b=primary(question),primary(old)
            same_value=str(answer.get('value','')).strip().casefold()==str(prior.get('value','')).strip().casefold()
            stop={'please','share','your','the','above','what','was','is','a','an','or','for','of','to','in','and','have','you'}
            ta,tb=set(a.split())-stop,set(b.split())-stop
            legacy_subset=min(len(ta),len(tb))>=4 and (ta<=tb or tb<=ta)
            if same_value and (a==b or legacy_subset or min(len(a),len(b))>=80 and (a.startswith(b) or b.startswith(a))):alias=old;break
        if alias:
            if (answer.get('at') or 0)<(result[alias].get('at') or 0):continue
            del result[alias]
        result[question]=answer
    for question,choices in checkboxes.items():
        latest=max((a for _,a in choices),key=lambda a:a.get('at') or 0)
        selected=[choice for choice,a in choices if str(a['value']).lower() in ('yes','true')]
        old=next((q for q in result if question_key(q)==question_key(question)),None)
        if old and (result[old].get('at') or 0)>(latest.get('at') or 0):continue
        if old:del result[old]
        result[question]={**latest,'value':'; '.join(selected) if selected else 'No selections recorded.'}
    return result


def record(answers,question,value,sources,stamp,*,field_key=''):
    result=current_answers(answers)
    key=question_key(question)
    for old,answer in list(result.items()):
        if question_key(old)==key or field_key and answer.get('field_key')==field_key:
            del result[old]
    result[question.strip().rstrip('*').strip()]={'value':value,'sources':sources,'at':stamp,**({'field_key':field_key} if field_key else {})}
    return result


def equivalent_question(a,b):
    """Only wording/order variations, never equal answers to unrelated questions."""
    if question_key(a)==question_key(b):return True
    ignored={'and','or','what','have','had','you','your','did','the','a','an'}
    x=set(question_key(a).split())-ignored;y=set(question_key(b).split())-ignored
    return len(x)>=8 and x==y


def consolidate(store):
    """Hide duplicate active answers; retain original IDs, wording and history."""
    from .store import dump
    count=0
    with store.connect(True) as c:
        rows=c.execute("SELECT a.* FROM answer a LEFT JOIN answer_review r ON r.answer_id=a.id WHERE coalesce(r.state,'ready')='ready' ORDER BY a.updated_at,a.id").fetchall()
        kept=[]
        for row in rows:
            canonical=next((r for r in kept if ' '.join(r['answer'].casefold().split())==' '.join(row['answer'].casefold().split()) and equivalent_question(r['question'],row['question'])),None)
            if not canonical:kept.append(row);continue
            c.execute("INSERT OR REPLACE INTO answer_review VALUES(?,'superseded',?,?)",(row['id'],'Duplicate of saved answer '+canonical['id'],dump(['answer:'+canonical['id']])))
            count+=1
    return count

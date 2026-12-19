"""Select between two exact, user-approved PDFs."""
from .roles import is_ai_role
from .store import dump, now

KEY = 'resume_pair'
FINISHED = {'applied','rejected','withdrawn','skipped','interview','assessment','offer','closed'}


def validate(store, document_id):
    doc = store.one("SELECT * FROM document WHERE id=? AND kind='pdf' AND purpose='resume' AND deleted_at IS NULL", (document_id,))
    email = store.get('profile', {}).get('email', '')
    if not doc or not email or doc['email'].lower() != email.lower():
        raise ValueError('Choose a readable PDF containing your saved application email')
    if not (store.root / doc['path']).is_file():
        raise ValueError('The selected résumé file is missing')
    return doc


def selected(store, job=None):
    pair = store.get(KEY)
    if not pair:
        return None
    slot = 'ai' if job is None or is_ai_role(job) else 'general'
    return approved_pdf(store, pair.get(slot))


def approved_pdf(store, document_id):
    doc = validate(store, document_id)
    if not doc['approved']:
        raise ValueError('Approve the selected résumé before applying')
    return doc


def configure(store, ai_id, general_id):
    if ai_id == general_id:
        raise ValueError('Choose separate PDFs for AI and other roles')
    for did in (ai_id, general_id):
        validate(store, did)
    pair = {'ai': ai_id, 'general': general_id}
    with store.connect(True) as con:
        if con.execute("SELECT 1 FROM run WHERE kind='apply' AND state='running' LIMIT 1").fetchone():
            raise ValueError('Wait for the active application to finish before replacing résumés')
        # Archive rather than delete: historical applications retain exact files.
        con.execute("UPDATE document SET approved=0,purpose='resume_archive' WHERE purpose='resume' AND id NOT IN (?,?)", (ai_id, general_id))
        con.execute('UPDATE document SET approved=1 WHERE id IN (?,?)', (ai_id, general_id))
        for key, value in [(KEY, pair), ('base_resume_review_pending', False)]:
            con.execute('INSERT INTO setting VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value', (key, dump(value)))
    store.event('document', 'Two approved PDFs selected: AI roles and software/data roles; submitted unchanged', details=pair)
    return pair


def assign(store, job_id):
    job = store.job(job_id)
    if not store.get(KEY) or not job or job['archived'] or job['submission_state'] != 'none' or job['status'] in FINISHED:
        return
    doc = selected(store, job)
    with store.connect(True) as con:
        # Recheck after acquiring the write lock; never rewrite submission evidence.
        current = con.execute('SELECT submission_state,archived,status FROM job WHERE id=?', (job_id,)).fetchone()
        if current['submission_state'] != 'none' or current['archived'] or current['status'] in FINISHED:
            return
        prior = con.execute('SELECT document_id,state FROM job_document WHERE job_id=?', (job_id,)).fetchone()
        changed = not prior or prior['document_id'] != doc['id'] or prior['state'] != 'original'
        con.execute("INSERT INTO job_document VALUES(?,?,NULL,'original','[]',?) ON CONFLICT(job_id) DO UPDATE SET document_id=excluded.document_id,source_id=NULL,state='original',changes='[]'", (job_id, doc['id'], now()))
        con.execute('UPDATE job SET document_id=? WHERE id=?', (doc['id'], job_id))
        con.execute("UPDATE task SET state='done',resolved_at=?,updated_at=? WHERE job_id=? AND kind='resume_review' AND state='open'", (now(), now(), job_id))
    if changed:
        store.event('resume_selected', 'Selected '+doc['name']+' for '+('AI roles' if is_ai_role(job) else 'software/data and other roles'), job_id, {'document_id':doc['id']})

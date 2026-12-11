from __future__ import annotations

import hashlib
import re
import subprocess
import tempfile
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

from docx import Document

from .store import Store, now, uid

EMAIL=re.compile(r'[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}')


def extract(path: Path) -> str:
    if path.suffix.lower()=='.pdf':
        result=subprocess.run(['pdftotext','-layout',str(path),'-'],capture_output=True,text=True,timeout=40)
        if result.returncode: raise ValueError('Could not read this PDF. Upload a text-based PDF or DOCX.')
        return result.stdout.strip()
    if path.suffix.lower()=='.docx':
        with zipfile.ZipFile(path) as z:
            if sum(i.file_size for i in z.infolist())>30_000_000: raise ValueError('Document expands beyond the size limit')
            root=ET.fromstring(z.read('word/document.xml'))
            ns={'w':'http://schemas.openxmlformats.org/wordprocessingml/2006/main'}
            tags={f'{{{ns["w"]}}}t':'text',f'{{{ns["w"]}}}tab':'\t',f'{{{ns["w"]}}}br':'\n'}
            return '\n'.join(''.join((e.text or '') if tags[e.tag]=='text' else tags[e.tag]
                                     for e in p.iter() if e.tag in tags)
                             for p in root.findall('.//w:p',ns))
    raise ValueError('Upload PDF or DOCX')


def add_document(store: Store, name: str, content: bytes, *, parent=None, approved=False,purpose='resume'):
    ext=Path(name).suffix.lower()
    if ext not in ('.pdf','.docx') or len(content)>15_000_000:
        raise ValueError('Choose a PDF or DOCX smaller than 15 MB')
    doc_id=uid()
    path=store.root/'documents'/f'{doc_id}{ext}'
    path.write_bytes(content)
    path.chmod(0o600)
    try: text=extract(path)
    except Exception:
        path.unlink()
        raise
    if not text:
        path.unlink(missing_ok=True)
        raise ValueError('This document has no readable text')
    emails=EMAIL.findall(text)
    store.execute('INSERT INTO document(id,name,kind,path,text,sha256,created_at,email,approved,parent_id,purpose) VALUES (?,?,?,?,?,?,?,?,?,?,?)',(doc_id,Path(name).name,ext[1:],str(path.relative_to(store.root)),text,hashlib.sha256(content).hexdigest(),now(),emails[0] if emails else '',int(approved),parent,purpose))
    return store.one('SELECT * FROM document WHERE id=?',(doc_id,))


def approved_resume(store: Store, email: str, kind='pdf'):
    from . import resume_policy
    if store.get(resume_policy.KEY):
        if kind != 'pdf': return None
        try: doc = resume_policy.selected(store)
        except ValueError: return None
        return doc if doc['email'].lower() == email.lower() else None
    return store.one("SELECT * FROM document WHERE approved=1 AND purpose='resume' AND deleted_at IS NULL AND kind=? AND lower(email)=lower(?) ORDER BY created_at DESC LIMIT 1",(kind,email))


def approve_resume(store: Store, pdf_id: str):
    from . import knowledge
    if store.get('resume_pair'):
        raise ValueError('Replace the AI or software/data PDF in Résumé settings')
    pdf=store.one("SELECT * FROM document WHERE id=? AND kind='pdf' AND purpose='resume' AND deleted_at IS NULL",(pdf_id,))
    source=store.one("SELECT * FROM document WHERE id=? AND kind='docx' AND purpose='resume' AND deleted_at IS NULL",(pdf['parent_id'],)) if pdf else None
    if not source: raise ValueError('Create a PDF from an uploaded DOCX, then approve the PDF to select both files')
    email=store.get('profile',{}).get('email','')
    if not email or any(d['email'].lower()!=email.lower() for d in (pdf,source)):
        raise ValueError('Both résumé files must contain your application email')
    if not all((store.root/d['path']).is_file() for d in (pdf,source)):
        raise ValueError('A résumé file is missing. Upload a new DOCX and create its PDF.')
    from .store import dump
    with store.connect(True) as con:
        con.execute("UPDATE document SET approved=0 WHERE purpose='resume'")
        con.execute('UPDATE document SET approved=1 WHERE id IN (?,?)',(pdf_id,source['id']))
        for key,value in [('base_resume_review_pending',False)]:
            con.execute('INSERT INTO setting VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',(key,dump(value)))
    store.event('document','Main résumé selected: original PDF and DOCX',details={'pdf_id':pdf_id,'docx_id':source['id']})
    knowledge.refresh_reviews(store,source['text'])
    return {'ok':True,'pdf_id':pdf_id,'docx_id':source['id']}


def refresh_application_resume(store: Store, job_id: str):
    """Select an unchanged approved résumé without altering submission history."""
    if store.get('resume_pair'):
        from .resume_policy import assign
        return assign(store, job_id)
    job=store.job(job_id)
    if not job or job['submission_state']!='none' or job['archived']: return
    base=approved_resume(store,store.get('profile',{}).get('email',''))
    selected=store.one('SELECT * FROM job_document WHERE job_id=?',(job_id,))
    if not base or not selected or selected['document_id']==base['id']: return
    store.execute("UPDATE job_document SET document_id=?,source_id=?,state='original',changes='[]' WHERE job_id=?",(base['id'],base['parent_id'],job_id))
    store.execute("UPDATE task SET state='done',resolved_at=?,updated_at=? WHERE job_id=? AND kind='resume_review' AND state='open'",(now(),now(),job_id))
    store.event('resume_updated','Using your newly approved main résumé instead of an older application copy',job_id,{'previous_document_id':selected['document_id'],'document_id':base['id']})


def delete_document(store: Store, doc_id: str):
    if doc_id in (store.get('resume_pair') or {}).values():
        raise ValueError('Replace this résumé with a new PDF instead of deleting an active version')
    paths=[]
    with store.connect(True) as con:
        row=con.execute('SELECT * FROM document WHERE id=? AND deleted_at IS NULL',(doc_id,)).fetchone()
        if not row: raise ValueError('This résumé is no longer available')
        if row['purpose']!='resume': raise ValueError('Delete résumés from the résumé library')
        rows=[row]
        if row['kind']=='docx':
            rows+=con.execute("SELECT * FROM document WHERE parent_id=? AND kind='pdf' AND purpose='resume' AND deleted_at IS NULL",(doc_id,)).fetchall()
        if any(d['approved'] for d in rows):
            con.execute("UPDATE document SET approved=0 WHERE purpose='resume'")
        retained=any(con.execute("""SELECT 1 WHERE
            EXISTS(SELECT 1 FROM job WHERE document_id=?) OR
            EXISTS(SELECT 1 FROM job_document WHERE document_id=? OR source_id=?) OR
            EXISTS(SELECT 1 FROM event WHERE job_id IS NOT NULL AND json_extract(details,'$.document_id')=?) OR
            EXISTS(SELECT 1 FROM task WHERE job_id IS NOT NULL AND json_extract(details,'$.document_id')=?)""",(item['id'],)*5).fetchone() for item in rows)
        for item in rows:
            path=(store.root/item['path']).resolve()
            if path.parent!=(store.root/'documents').resolve(): raise ValueError('Invalid résumé file location')
            # Keep exact files referenced by application history or a reviewed variant.
            if retained:
                con.execute('UPDATE document SET approved=0,deleted_at=? WHERE id=?',(now(),item['id']))
            else:
                con.execute('UPDATE document SET parent_id=NULL WHERE parent_id=?',(item['id'],))
                con.execute('DELETE FROM document WHERE id=?',(item['id'],))
                paths.append(path)
    for path in paths: path.unlink(missing_ok=True)
    store.event('document','Résumé removed from library' if retained else 'Résumé deleted',details={'name':row['name'],'retained_for_history':retained})
    return {'ok':True,'retained_for_history':retained,'deleted_ids':[d['id'] for d in rows]}


def to_pdf(store: Store, docx_path: Path) -> bytes:
    with tempfile.TemporaryDirectory(dir=store.root) as td:
        output=Path(td)
        command=['libreoffice',f'-env:UserInstallation={output.as_uri()}/office','--headless','--convert-to','pdf','--outdir',td,str(docx_path)]
        r=subprocess.run(command,capture_output=True,text=True,timeout=75)
        result=output/(docx_path.stem+'.pdf')
        if r.returncode or not result.exists(): raise ValueError('PDF conversion failed; check LibreOffice installation')
        return result.read_bytes()


def create_pdf(store: Store, doc_id: str):
    source=store.one("SELECT * FROM document WHERE id=? AND kind='docx' AND purpose='resume' AND deleted_at IS NULL",(doc_id,))
    if not source: raise ValueError('Choose an uploaded DOCX résumé')
    existing=store.one("SELECT * FROM document WHERE parent_id=? AND kind='pdf' AND purpose='resume' AND deleted_at IS NULL ORDER BY created_at DESC LIMIT 1",(doc_id,))
    if existing: return existing
    content=to_pdf(store,store.root/source['path'])
    return add_document(store,Path(source['name']).stem+'.pdf',content,parent=doc_id)


def letter(store: Store, job_id: str, text: str):
    doc=Document()
    profile=store.get('profile',{})
    doc.add_heading(profile.get('name',''),0)
    doc.add_paragraph(profile.get('email',''))
    for paragraph in text.split('\n\n'): doc.add_paragraph(paragraph)
    path=store.root/'documents'/f'{uid()}.docx'
    doc.save(path)
    try:
        return add_document(store,'Cover letter.pdf',to_pdf(store,path),parent=job_id,purpose='cover_letter')
    finally: path.unlink(missing_ok=True)

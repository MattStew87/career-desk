from __future__ import annotations

import contextlib
from contextvars import ContextVar
import json
import os
import secrets
import sqlite3
import time
from pathlib import Path
from typing import Any

from cryptography.fernet import Fernet
from .roles import evaluation_priority


def uid() -> str:
    return secrets.token_hex(12)


def now() -> float:
    return time.time()


def dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def preserve_posting(requirements, previous):
    """Refresh assessment fields without replacing existing publisher evidence."""
    original = json.loads(previous).get('posting')
    if not original:
        return requirements
    incoming = json.loads(requirements)
    current = incoming.get('posting') or {}
    posting = {**current, **original}
    if current.get('provenance') and original.get('provenance'):
        posting['provenance'] = {**current['provenance'], **original['provenance']}
    incoming['posting'] = posting
    return dump(incoming)


class Store:
    def __init__(self, directory: Path):
        self._read_connection=ContextVar('career_read_connection',default=None)
        self.root = directory.resolve()
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(self.root, 0o700)
        for name in ("documents", "evidence", "browsers", "codex", "backups"):
            (self.root / name).mkdir(exist_ok=True, mode=0o700)
        key = self.root / "vault.key"
        if not key.exists():
            fd = os.open(key, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(Fernet.generate_key())
        self.vault = Fernet(key.read_bytes())
        self.path = self.root / "career.sqlite3"
        with self.connect() as con:
            from .sessions.schema import SCHEMA as SESSION_SCHEMA
            con.executescript(SCHEMA+SESSION_SCHEMA)
            if 'purpose' not in {r[1] for r in con.execute('PRAGMA table_info(document)')}:
                con.execute("ALTER TABLE document ADD COLUMN purpose TEXT NOT NULL DEFAULT 'resume'")
            columns={r[1] for r in con.execute('PRAGMA table_info(document)')}
            if 'deleted_at' not in columns:
                con.execute('ALTER TABLE document ADD COLUMN deleted_at REAL')
            if 'priority' not in {r[1] for r in con.execute('PRAGMA table_info(run)')}:
                con.execute('ALTER TABLE run ADD COLUMN priority INTEGER NOT NULL DEFAULT 10')
            row=con.execute("SELECT value FROM setting WHERE key='profile'").fetchone()
            profile=json.loads(row['value']) if row else {}
            if 'pine_current' in profile:
                current=profile.pop('pine_current')
                if isinstance(current,bool):
                    answer='Yes, currently working there.' if current else 'No, ended in June 2025.'
                    con.execute('INSERT OR IGNORE INTO answer VALUES(?,?,?,?,?)',
                                (uid(),'Are you still working at Example Systems?',answer,'user',now()))
                con.execute("UPDATE setting SET value=? WHERE key='profile'",(dump(profile),))
        os.chmod(self.path, 0o600)
        from .networking import setup
        setup(self)
        from .portals import SCHEMA as PORTAL_SCHEMA
        with self.connect() as con:con.executescript(PORTAL_SCHEMA)
        from .posting_health import SCHEMA as POSTING_SCHEMA
        with self.connect() as con:con.executescript(POSTING_SCHEMA)
        self.remove_retired_resume_settings()

    def remove_retired_resume_settings(self):
        """Remove obsolete controls, retaining all documents and application evidence."""
        profile = self.get('profile', {})
        obsolete = self.one("SELECT 1 FROM setting WHERE key IN ('tailor_resume','resume_families')")
        if 'tailor_resume' not in profile and not obsolete:
            return
        self.backup()
        with self.connect(True) as con:
            row = con.execute("SELECT value FROM setting WHERE key='profile'").fetchone()
            current = json.loads(row['value']) if row else {}
            if 'tailor_resume' in current:
                current.pop('tailor_resume')
                con.execute("UPDATE setting SET value=? WHERE key='profile'", (dump(current),))
            con.execute("DELETE FROM setting WHERE key IN ('tailor_resume','resume_families')")

    @contextlib.contextmanager
    def connect(self, immediate: bool = False):
        con = sqlite3.connect(self.path, timeout=20)
        con.row_factory = sqlite3.Row
        from .saic_review import identity
        con.create_function('saic_job',5,identity,deterministic=True)
        con.execute("PRAGMA foreign_keys=ON")
        con.execute("PRAGMA journal_mode=WAL")
        try:
            if immediate:
                con.execute("BEGIN IMMEDIATE")
            yield con
            con.commit()
        except BaseException:
            con.rollback()
            raise
        finally:
            con.close()

    @contextlib.contextmanager
    def read_snapshot(self):
        """Batch synchronous dashboard reads in one consistent, read-only snapshot.

        Do not await or start child tasks inside this context. ContextVar keeps
        independent request/thread contexts separate; finally always releases it.
        """
        if self._read_connection.get() is not None:
            yield self
            return
        with self.connect() as con:
            con.execute('PRAGMA query_only=ON')
            con.execute('BEGIN')
            token=self._read_connection.set(con)
            try:yield self
            finally:self._read_connection.reset(token)

    @contextlib.contextmanager
    def snapshot_connection(self):
        with self.read_snapshot():
            yield self._read_connection.get()

    def rows(self, sql: str, args=()) -> list[dict]:
        connection=self._read_connection.get()
        if connection is not None:
            return [dict(r) for r in connection.execute(sql,args).fetchall()]
        with self.connect() as c:
            return [dict(r) for r in c.execute(sql, args).fetchall()]

    def one(self, sql: str, args=()) -> dict | None:
        rs = self.rows(sql, args)
        return rs[0] if rs else None

    def execute(self, sql: str, args=()):
        with self.connect() as c:
            c.execute(sql, args)

    def get(self, key: str, default=None):
        row = self.one("SELECT value FROM setting WHERE key=?", (key,))
        return json.loads(row["value"]) if row else default

    def set(self, key: str, value):
        self.execute("INSERT INTO setting VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, dump(value)))

    def secret(self, key: str, value=None, *, delete=False):
        if delete:
            self.execute("DELETE FROM secret WHERE key=?", (key,))
            return None
        if value is not None:
            self.execute("INSERT INTO secret VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, self.vault.encrypt(dump(value).encode()).decode()))
            return None
        row = self.one("SELECT value FROM secret WHERE key=?", (key,))
        return json.loads(self.vault.decrypt(row["value"].encode())) if row else None

    def event(self, kind: str, text: str, job_id: str | None = None, details=None):
        self.execute("INSERT INTO event VALUES (?,?,?,?,?,?)", (uid(), job_id, kind, text, dump(details or {}), now()))

    def watch_submission_inbox(self):
        self.set('submission_mail_watch_until',max(self.get('submission_mail_watch_until',0),now()+300))
        self.set('mail_scheduled',0)

    def task(self, kind: str, title: str, body: str, job_id=None, *, key=None, due=None, details=None, priority=2):
        task_id = uid()
        key = key or f"{kind}:{job_id or 'global'}"
        with self.connect(True) as c:
            old = c.execute("SELECT id FROM task WHERE dedup_key=? AND state='open'", (key,)).fetchone()
            if old:
                return old[0]
            c.execute("INSERT INTO task VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", (task_id, job_id, kind, title, body, priority, 'open', due, dump(details or {}), key, now(), now(), None))
        return task_id

    def snooze_task(self, task_id: str, until: float | None):
        with self.connect(True) as c:
            row=c.execute("SELECT details FROM task WHERE id=? AND state='open'",(task_id,)).fetchone()
            if not row: return
            details=json.loads(row['details'])
            if until is None: details.pop('snoozed_until',None)
            else: details['snoozed_until']=until
            c.execute('UPDATE task SET details=?,updated_at=? WHERE id=?',(dump(details),now(),task_id))

    def enqueue(self, kind: str, job_id=None, payload=None, *, delay=0, priority=None):
        with self.connect(True) as c:
            from .sessions import enabled, member
            if job_id and kind in ('apply','network_score','evaluate','posting_check','questions'):
                from .saic_review import protected
                if protected(c,job_id):return None
            if kind=='apply' and enabled(c) and not member(c,job_id):
                return None
            state='queued'
            if kind=='evaluate' and job_id and enabled(c):
                from .sessions import screening_priority
                staged=c.execute("""SELECT j.title,j.location,j.description,j.created_at,j.posted_at,b.started
                    FROM job j JOIN batch_item i ON i.job_id=j.id JOIN daily_batch b ON b.id=i.batch_id
                    WHERE j.id=? AND j.archived=1 AND j.status='discovered'
                    AND b.state='searching' AND i.approved=0""",(job_id,)).fetchone()
                if staged:
                    state='staged'
                    priority=screening_priority(dict(staged))
            old = c.execute("SELECT id FROM run WHERE kind=? AND job_id IS ? AND payload=? AND state IN ('queued','running','staged')", (kind, job_id, dump(payload or {}))).fetchone()
            if old:
                return old[0]
            if priority is None:
                job = c.execute('SELECT title,company,description,location FROM job WHERE id=?', (job_id,)).fetchone() if job_id and kind in ('evaluate','apply') else None
                priority = evaluation_priority(dict(job)) if job else 10
            run_id = uid()
            c.execute("INSERT INTO run(id,kind,job_id,payload,state,available_at,created_at,updated_at,priority) VALUES (?,?,?,?,?,?,?,?,?)", (run_id, kind, job_id, dump(payload or {}), state, now()+delay, now(), now(), priority))
        return run_id

    def claim(self,kinds=None,*,evaluation_staged=None,first_attempt_only=False):
        with self.connect(True) as c:
            from .company_policy import company_key
            c.create_function('career_company_key',1,company_key,deterministic=True)
            scope=' AND kind IN ('+','.join('?' for _ in kinds)+')' if kinds else ''
            if first_attempt_only:scope+=' AND r.attempts=0'
            if evaluation_staged is not None:
                staged="EXISTS(SELECT 1 FROM job q JOIN batch_item b ON b.job_id=q.id WHERE q.id=r.job_id AND q.archived=1 AND b.position IS NULL)"
                scope+=" AND r.kind='evaluate' AND "+(staged if evaluation_staged else "NOT "+staged)
            from .sessions import claim_filter
            scope+=claim_filter(c,kinds)
            from .saic_review import SQL
            scope+=f" AND (r.job_id IS NULL OR r.kind='mail' OR NOT EXISTS(SELECT 1 FROM job j WHERE j.id=r.job_id AND {SQL}))"
            cooling=c.execute("SELECT value FROM setting WHERE key='provider_cooldown'").fetchone()
            if cooling and json.loads(cooling['value']).get('until',0)>now():
                scope+=" AND kind NOT IN ('apply','evaluate','network_score','answer','questions')"
            mode_row=c.execute("SELECT value FROM setting WHERE key='application_drain'").fetchone()
            mode=json.loads(mode_row['value']) if mode_row else {}
            drain_args=()
            if mode.get('enabled'):
                scope+=" AND (kind IN ('mail','posting_check','answer') OR (kind='apply' AND job_id IN (SELECT value FROM json_each(?))))"
                drain_args=(dump(mode.get('job_ids',[])) if not mode.get('completed_at') else '[]',)
            prefs=c.execute("SELECT value FROM setting WHERE key='preferences'").fetchone()
            if not prefs or json.loads(prefs['value']).get('paused',True):scope+=" AND kind NOT IN ('company_board','contact_email','reader_repair')"
            scope+=" AND (r.kind<>'apply' OR NOT EXISTS(SELECT 1 FROM posting_check p WHERE p.job_id=r.job_id AND p.state IN ('pending','unknown','closed')))"
            employer=" AND (r.kind<>'apply' OR NOT EXISTS(SELECT 1 FROM run other JOIN job active ON active.id=other.job_id JOIN job candidate ON candidate.id=r.job_id WHERE other.kind='apply' AND other.state='running' AND career_company_key(active.company)=career_company_key(candidate.company)))"
            r = c.execute("SELECT * FROM run r WHERE state='queued' AND available_at<=? AND (job_id IS NULL OR NOT EXISTS(SELECT 1 FROM run other WHERE other.job_id=r.job_id AND other.state='running'))"+scope+employer+" ORDER BY CASE kind WHEN 'answer' THEN -1 WHEN 'mail' THEN 0 WHEN 'apply' THEN 1 WHEN 'questions' THEN 2 WHEN 'import' THEN 3 WHEN 'evaluate' THEN 4 ELSE 5 END,priority,created_at LIMIT 1", (now(),*(kinds or ()),*drain_args)).fetchone()
            if not r:
                return None
            c.execute("UPDATE run SET state='running',attempts=attempts+1,updated_at=? WHERE id=?", (now(), r['id']))
            return dict(r)

    def finish(self, run_id, state='done', error=None):
        self.execute("UPDATE run SET state=?,error=?,updated_at=? WHERE id=?", (state, error, now(), run_id))

    def job(self, job_id):
        r = self.one("SELECT * FROM job WHERE id=?", (job_id,))
        if r:
            for k in ('fit', 'requirements', 'answers'):
                r[k] = json.loads(r[k])
            number = r['requirements'].get('posting', {}).get('requisition')
            if number:
                r['requisition'] = number
        return r

    def upsert_job(self, values: dict) -> tuple[str, bool]:
        from .saic_review import belongs
        if values.get('status')=='discovered' and belongs(values):
            return None,False
        key = values.get('external_key') or values.get('url') or f"manual:{uid()}"
        with self.connect(True) as c:
            found = c.execute("SELECT id,status FROM job WHERE external_key=? OR (url<>'' AND url=?)", (key, values.get('url', ''))).fetchone()
            if not found and key.startswith('ashby:') and values.get('url','').startswith('https://jobs.ashbyhq.com/PrimeIntellect/'):
                legacy='https://primeintellect.one/careers/'+key.split(':',1)[1]
                found=c.execute("SELECT id,status FROM job WHERE external_key=? OR url=?", (legacy,legacy)).fetchone()
            from .sessions import enabled, collect
            staging=values.get('status')=='discovered' and enabled(c)
            if found and not staging:
                c.execute("UPDATE job SET last_seen=? WHERE id=?", (now(), found['id']))
                return found['id'], False
            job_id = uid()
            fields = {'id':job_id,'external_key':key,'company':'','title':'','url':'','apply_url':'','description':'','location':'','source':'manual','status':'saved','salary_min':None,'salary_max':None,'currency':'USD','salary_period':'year','fit':'{}','requirements':'{}','answers':'{}','notes':'','created_at':now(),'updated_at':now(),'last_seen':now(),'applied_at':None,'posted_at':None,'document_id':None,'submission_state':'none','archived':0}
            fields.update({k:v for k,v in values.items() if k in fields and k!='id'})
            posting = {k: values[k] for k in ('requisition','discovery_url','provenance','platform','posting_id') if values.get(k)}
            if posting:
                if fields['url']:
                    posting['posting_url'] = fields['url']
                requirements = fields['requirements']
                requirements = json.loads(requirements) if isinstance(requirements, str) else dict(requirements)
                requirements['posting'] = {**posting, **requirements.get('posting', {})}
                fields['requirements'] = dump(requirements)
            elif isinstance(fields['requirements'], dict):
                fields['requirements'] = dump(fields['requirements'])
            if staging:
                return collect(c,values,key,found,fields)
            c.execute(f"INSERT INTO job ({','.join(fields)}) VALUES ({','.join('?' for _ in fields)})",tuple(fields.values()))
        self.event('added', 'Added to applications' if values.get('applied_at') else 'Job saved', job_id)
        from .networking import referral_label,ensure_referral
        job=self.job(job_id)
        if referral_label(self,job):ensure_referral(self,job)
        return job_id, True

    def update_job(self, job_id, *, expected=None, **fields):
        allowed={'company','title','url','apply_url','description','location','source','status','salary_min','salary_max','currency','salary_period','fit','requirements','answers','notes','updated_at','applied_at','posted_at','document_id','submission_state','archived'}
        assert fields.keys() <= allowed
        for k in ('fit','requirements','answers'):
            if k in fields and not isinstance(fields[k],str): fields[k]=dump(fields[k])
        fields['updated_at']=now()
        with self.connect('requirements' in fields) as c:
            if 'requirements' in fields:
                row = c.execute('SELECT requirements FROM job WHERE id=?', (job_id,)).fetchone()
                if row:
                    fields['requirements'] = preserve_posting(fields['requirements'], row['requirements'])
            where='id=?';parameters=[job_id]
            if expected is not None:
                where+=" AND updated_at=? AND status=? AND submission_state=? AND archived=? AND json_extract(fit,'$.manual_approved') IS ?"
                parameters.extend((expected['updated_at'],expected['status'],expected['submission_state'],
                                   expected['archived'],expected['fit'].get('manual_approved')))
            changed=c.execute(f"UPDATE job SET {','.join(k+'=?' for k in fields)} WHERE {where}",
                              (*fields.values(),*parameters))
            if expected is not None:return bool(changed.rowcount)

    def backup(self) -> Path:
        target=self.root/'backups'/f"career-{int(now())}.sqlite3"
        with self.connect() as source, sqlite3.connect(target) as dest:
            source.backup(dest)
        os.chmod(target,0o600)
        return target


SCHEMA = """
CREATE TABLE IF NOT EXISTS setting(key TEXT PRIMARY KEY,value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS secret(key TEXT PRIMARY KEY,value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS session(hash TEXT PRIMARY KEY,expires REAL NOT NULL);
CREATE TABLE IF NOT EXISTS job(
 id TEXT PRIMARY KEY,external_key TEXT UNIQUE NOT NULL,company TEXT NOT NULL,title TEXT NOT NULL,
 url TEXT NOT NULL,apply_url TEXT NOT NULL,description TEXT NOT NULL,location TEXT NOT NULL,source TEXT NOT NULL,status TEXT NOT NULL,
 salary_min REAL,salary_max REAL,currency TEXT NOT NULL,salary_period TEXT NOT NULL,
 fit TEXT NOT NULL,requirements TEXT NOT NULL,answers TEXT NOT NULL,notes TEXT NOT NULL,
 created_at REAL NOT NULL,updated_at REAL NOT NULL,last_seen REAL NOT NULL,applied_at REAL,posted_at TEXT,
 document_id TEXT,submission_state TEXT NOT NULL,archived INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS jobs_page_newest ON job(archived,coalesce(applied_at,created_at) DESC,created_at DESC,id);
CREATE INDEX IF NOT EXISTS jobs_page_score ON job(archived,CASE WHEN json_type(fit,'$.score') IN ('integer','real') THEN json_extract(fit,'$.score') END DESC,coalesce(applied_at,created_at) DESC,created_at DESC,id);
CREATE INDEX IF NOT EXISTS jobs_search ON job(archived,title,company,notes);
CREATE INDEX IF NOT EXISTS jobs_employer_recent ON job(lower(company),created_at DESC);
CREATE INDEX IF NOT EXISTS jobs_url ON job(url);
CREATE INDEX IF NOT EXISTS jobs_status ON job(status,archived,created_at);
CREATE INDEX IF NOT EXISTS jobs_dashboard ON job(archived,status,submission_state,id,json_type(fit,'$.score'),json_extract(fit,'$.score'));
CREATE INDEX IF NOT EXISTS jobs_confirmed_at ON job(applied_at,submission_state) WHERE applied_at IS NOT NULL;
CREATE TABLE IF NOT EXISTS event(id TEXT PRIMARY KEY,job_id TEXT REFERENCES job(id),kind TEXT,text TEXT,details TEXT,created_at REAL);
CREATE INDEX IF NOT EXISTS alert_posting_lookup ON event(json_extract(details,'$.source_url'),job_id) WHERE kind='job_alert_import';
CREATE INDEX IF NOT EXISTS event_job ON event(job_id,created_at);
CREATE INDEX IF NOT EXISTS event_recent ON event(created_at DESC);
CREATE INDEX IF NOT EXISTS event_kind_recent ON event(kind,created_at,job_id);
CREATE TABLE IF NOT EXISTS task(id TEXT PRIMARY KEY,job_id TEXT REFERENCES job(id),kind TEXT,title TEXT,body TEXT,priority INTEGER,state TEXT,due REAL,details TEXT,dedup_key TEXT,created_at REAL,updated_at REAL,resolved_at REAL);
CREATE UNIQUE INDEX IF NOT EXISTS open_task_key ON task(dedup_key) WHERE state='open';
CREATE INDEX IF NOT EXISTS task_job_state ON task(job_id,state,kind,priority,updated_at DESC);
CREATE TABLE IF NOT EXISTS run(id TEXT PRIMARY KEY,kind TEXT,job_id TEXT REFERENCES job(id),payload TEXT,state TEXT,available_at REAL,created_at REAL,updated_at REAL,attempts INTEGER NOT NULL DEFAULT 0,error TEXT,priority INTEGER NOT NULL DEFAULT 10);
CREATE INDEX IF NOT EXISTS run_by_stage ON run(state,kind,job_id);
CREATE INDEX IF NOT EXISTS run_ready ON run(state,available_at);
CREATE INDEX IF NOT EXISTS run_job_kind_state ON run(job_id,kind,state);
CREATE TABLE IF NOT EXISTS source(id TEXT PRIMARY KEY,kind TEXT,name TEXT,locator TEXT,enabled INTEGER DEFAULT 1,last_checked REAL,last_error TEXT,count INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS document(id TEXT PRIMARY KEY,name TEXT,kind TEXT,path TEXT,text TEXT,sha256 TEXT,created_at REAL,email TEXT,approved INTEGER DEFAULT 0,parent_id TEXT,purpose TEXT NOT NULL DEFAULT 'resume',deleted_at REAL);
CREATE TABLE IF NOT EXISTS message(id TEXT PRIMARY KEY,thread_id TEXT,sender TEXT,subject TEXT,body TEXT,received_at REAL,job_id TEXT REFERENCES job(id),category TEXT,details TEXT,processed INTEGER DEFAULT 0);
CREATE INDEX IF NOT EXISTS message_job_received ON message(job_id,received_at DESC);
CREATE TABLE IF NOT EXISTS draft(id TEXT PRIMARY KEY,job_id TEXT REFERENCES job(id),message_id TEXT,recipient TEXT,subject TEXT,body TEXT,state TEXT,created_at REAL,sent_at REAL);
CREATE TABLE IF NOT EXISTS usage(id TEXT PRIMARY KEY,provider TEXT,model TEXT,purpose TEXT,input_tokens INTEGER,output_tokens INTEGER,cost REAL,job_id TEXT,created_at REAL);
CREATE INDEX IF NOT EXISTS usage_created ON usage(created_at);
CREATE TABLE IF NOT EXISTS usage_detail(usage_id TEXT PRIMARY KEY REFERENCES usage(id),cached_tokens INTEGER,reasoning_tokens INTEGER,estimated_cost REAL,outcome TEXT,details TEXT);
CREATE TABLE IF NOT EXISTS delivery(id TEXT PRIMARY KEY,channel TEXT,dedup_key TEXT UNIQUE,payload TEXT,state TEXT,attempts INTEGER DEFAULT 0,created_at REAL,sent_at REAL,error TEXT);
CREATE TABLE IF NOT EXISTS answer(id TEXT PRIMARY KEY,question TEXT UNIQUE,answer TEXT,source TEXT,updated_at REAL);
CREATE TABLE IF NOT EXISTS browser_session(job_id TEXT PRIMARY KEY REFERENCES job(id),url TEXT,state TEXT,reason TEXT,updated_at REAL);
CREATE TABLE IF NOT EXISTS job_document(job_id TEXT PRIMARY KEY REFERENCES job(id),document_id TEXT REFERENCES document(id),source_id TEXT REFERENCES document(id),state TEXT,changes TEXT,created_at REAL);
CREATE TABLE IF NOT EXISTS company_slot(job_id TEXT PRIMARY KEY REFERENCES job(id),company_key TEXT NOT NULL,created_at REAL NOT NULL);
CREATE INDEX IF NOT EXISTS company_slot_window ON company_slot(company_key,created_at);
CREATE TABLE IF NOT EXISTS company_override(job_id TEXT PRIMARY KEY REFERENCES job(id),reason TEXT NOT NULL,created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS evidence(id TEXT PRIMARY KEY,category TEXT NOT NULL,text TEXT NOT NULL,source TEXT NOT NULL,state TEXT NOT NULL DEFAULT 'verified',updated_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS answer_review(answer_id TEXT PRIMARY KEY REFERENCES answer(id) ON DELETE CASCADE,state TEXT NOT NULL DEFAULT 'ready',note TEXT NOT NULL DEFAULT '',sources TEXT NOT NULL DEFAULT '[]');
CREATE TABLE IF NOT EXISTS answer_revision(id TEXT PRIMARY KEY,answer_id TEXT,question TEXT,answer TEXT,reason TEXT,created_at REAL);
CREATE TABLE IF NOT EXISTS company_lead(id TEXT PRIMARY KEY,name TEXT,source TEXT,url TEXT,details TEXT,state TEXT,created_at REAL);
CREATE INDEX IF NOT EXISTS leads_employer_recent ON company_lead(lower(name),created_at DESC) WHERE state='new';
CREATE INDEX IF NOT EXISTS lead_state_created ON company_lead(state,created_at DESC);
CREATE TABLE IF NOT EXISTS result_cache(key TEXT PRIMARY KEY,value TEXT NOT NULL,created_at REAL NOT NULL);
"""

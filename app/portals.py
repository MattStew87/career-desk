"""Candidate-portal bookmarks and honest, recurring human check reminders."""
import ipaddress
import re
from urllib.parse import urlsplit
from .net import canonical_url
from .store import now,uid

SCHEMA='''CREATE TABLE IF NOT EXISTS employer_portal(
 id TEXT PRIMARY KEY,company TEXT NOT NULL,url TEXT NOT NULL UNIQUE,
 last_checked REAL,next_check REAL NOT NULL,created_at REAL NOT NULL);
 CREATE INDEX IF NOT EXISTS employer_portal_due ON employer_portal(next_check);'''

def schedule(store):
    # Greenhouse documents one shared candidate portal, independent of whether
    # an individual employer sends a portal link in its receipt email.
    if not store.get('greenhouse_portal_added',False) and store.one("SELECT id FROM job WHERE source LIKE 'greenhouse:%' AND submission_state IN ('confirmed','confirmed_manual','manual','pending') LIMIT 1"):
        stamp=now()
        store.execute('INSERT OR IGNORE INTO employer_portal VALUES(?,?,?,?,?,?)',(uid(),'MyGreenhouse','https://my.greenhouse.com',None,stamp,stamp))
        store.set('greenhouse_portal_added',True)
    due=store.rows('SELECT id FROM employer_portal WHERE next_check<=?',(now(),))
    if not due:
        store.execute("UPDATE task SET state='done',resolved_at=?,updated_at=? WHERE dedup_key='portals:due' AND state='open'",(now(),now()))
        return
    latest=store.one("SELECT state,resolved_at FROM task WHERE dedup_key='portals:due' ORDER BY created_at DESC LIMIT 1")
    if latest and latest['state']=='done' and (latest['resolved_at'] or 0)>now()-86400:return
    body=f"{len(due)} employer portal{'s' if len(due)!=1 else ''} due for a check. Look for updates that may not arrive by email."
    tid=store.task('portal','Check employer portals',body,key='portals:due',priority=2)
    store.execute('UPDATE task SET body=? WHERE id=?',(body,tid))

def checked(store,pid):
    stamp=now()
    with store.connect(True) as c:
        if not c.execute('UPDATE employer_portal SET last_checked=?,next_check=? WHERE id=?',(stamp,stamp+86400,pid)).rowcount:raise ValueError('Portal not found')
    schedule(store)
    store.event('portal_checked','You checked an employer portal',details={'portal_id':pid})

def install(app,store):
    @app.get('/api/portals')
    async def list_portals():
        return [{**p,'due':p['next_check']<=now()} for p in store.rows('SELECT * FROM employer_portal ORDER BY next_check,company')]
    @app.post('/api/portals')
    async def add_portal(body:dict):
        company=str(body.get('company','')).strip();url=canonical_url(str(body.get('url','')))
        p=urlsplit(url)
        if not company or len(company)>200:raise ValueError('Enter the employer name')
        if p.scheme!='https' or p.port not in (None,443) or p.fragment:raise ValueError('Use the secure candidate portal link')
        host=p.hostname or ''
        try:address=ipaddress.ip_address(host)
        except ValueError:address=None
        if host=='localhost' or host.endswith(('.local','.internal','.localhost')) or address and not address.is_global:raise ValueError('Use a public employer portal')
        if re.search(r'(?:ashbyhq\.com|greenhouse\.io)$',host) and re.search(r'/(?:jobs/\d+|[a-f0-9-]{36})(?:/|$)',p.path):raise ValueError('That is a job posting. Use the candidate portal that shows your applications.')
        existing=store.one('SELECT id FROM employer_portal WHERE url=?',(url,))
        if existing:return existing
        pid=uid();stamp=now()
        store.execute('INSERT INTO employer_portal VALUES(?,?,?,?,?,?)',(pid,company,url,None,stamp,stamp))
        schedule(store)
        return {'id':pid}
    @app.post('/api/portals/{pid}/checked')
    async def mark_checked(pid:str):checked(store,pid);return {'ok':True}
    @app.delete('/api/portals/{pid}')
    async def remove_portal(pid:str):
        with store.connect(True) as c:
            c.execute('DELETE FROM employer_portal WHERE id=?',(pid,))
        schedule(store)
        return {'ok':True}

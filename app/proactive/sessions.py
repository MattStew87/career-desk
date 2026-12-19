"""Durable discovery cursor and ranked, bounded preparation for a manually started search."""
import asyncio
from collections import Counter
import json
import math

from ..company_policy import company_key
from ..providers import ProviderUnavailable, TemporaryProviderError
from ..research_access import ResearchUnavailable
from ..store import dump, now, uid
from .identity import duplicate, profile

SKIPS = """FROM network_pick k JOIN network_status s USING(person_id)
           WHERE s.status='skipped' AND k.replaced_by IS NULL"""
METHODS = ('email', 'direct', 'connect', 'premium')


def latest(store):
    return store.one('SELECT * FROM network_session ORDER BY created_at DESC LIMIT 1')


def change(store, action):
    with store.connect(True) as db:
        active = db.execute("SELECT * FROM network_session WHERE state<>'finished'").fetchone()
        if action in ('start', 'replenish'):
            if active:
                raise ValueError('Finish the current people search first.')
            replace = action == 'replenish'
            goal = min(50, db.execute('SELECT count(*) ' + SKIPS).fetchone()[0]) if replace else 50
            if not goal:
                raise ValueError('There are no skipped people to replace.')
            sid = uid()
            db.execute("""INSERT INTO network_session(id,state,goal,created_at,replenishing)
                          VALUES(?,'running',?,?,?)""", (sid, goal, now(), replace))
            if replace:
                db.execute("""UPDATE network_candidate SET session_id=? WHERE url IN
                              (SELECT url FROM network_candidate WHERE state='queued'
                               ORDER BY score DESC LIMIT ?)""", (sid, goal * 4))
        elif action == 'finish':
            if not active or active['state']!='paused':
                raise ValueError('Pause the people search before ending it.')
            db.execute("""UPDATE network_session SET state='finished',revision=revision+1,
                       reason='Search ended. Your prepared contacts are saved.' WHERE id=?""",(active['id'],))
        elif action in ('pause', 'resume'):
            target = 'paused' if action == 'pause' else 'running'
            if not active:
                raise ValueError('There is no active people search.')
            if active['state'] != target:
                db.execute("""UPDATE network_session SET state=?,revision=revision+1,reason='',
                              interruptions=0,available_at=0 WHERE id=?""",(target, active['id']))
        else:
            raise ValueError('Unknown session action.')
    return latest(store)


def _current(db, session):
    return db.execute("""SELECT * FROM network_session WHERE id=? AND revision=? AND state='running'""",
                      (session['id'], session['revision'])).fetchone()


def ingest(store, session, candidates, discovered=None):
    """Save a page and advance its cursor in the same commit."""
    sid = session['id']
    with store.connect(True) as db:
        current = _current(db, session)
        if not current or current['page'] != session['page']:
            return
        graded = 0
        for candidate in candidates:
            try:
                url = profile(candidate['url'])
                name = ' '.join(candidate['name'].split())[:200]
                company = ' '.join(candidate['company'].split())[:200]
                employer = company_key(company) or company.casefold()
                key = name.casefold() + '|' + employer
                score = max(0, min(100, int(candidate['score'])))
            except (ValueError, KeyError, TypeError, AttributeError):
                continue
            if not name or not company:
                continue
            data = dict(candidate, url=url, name=name, company=company)
            if duplicate(db, data):
                continue
            audience = 'opportunity' if candidate.get('audience') == 'opportunity' else 'relationship'
            saved = db.execute("""INSERT OR IGNORE INTO network_candidate
                (url,identity,session_id,employer,score,audience,info,state) VALUES(?,?,?,?,?,?,?,?)""",
                (url, key, sid, employer, score, audience, dump(data) if score else '{}',
                 'queued' if score else 'filtered'))
            if not saved.rowcount:
                db.execute("""UPDATE network_candidate SET info=?,score=?,audience=?,session_id=?,state='queued',error=''
                              WHERE url=? AND identity=? AND state IN ('queued','deferred')
                              AND (session_id<>? OR score<?) AND ?>0""",
                           (dump(data), score, audience, sid, url, key, sid, score, score))
                continue
            graded += 1
        collected = graded if discovered is None else max(discovered,graded)
        db.execute("""UPDATE network_session SET discovered=discovered+?,graded=graded+?,page=page+1,
                      interruptions=0,available_at=0,reason='' WHERE id=?""",(collected, graded, sid))


def shortlist(store, session):
    """Target a 70/30 mix within a narrow score band. Never fill with a weak match."""
    sid = session['id']
    count = Counter()
    opportunities = 0
    for item in store.rows("SELECT employer,audience FROM network_candidate WHERE session_id=? AND state='ready'",(sid,)):
        count[item['employer']] += 1
        opportunities += item['audience'] == 'opportunity'
    pool = store.rows("""SELECT url,score,employer,audience FROM network_candidate
                         WHERE session_id=? AND state='queued' ORDER BY score DESC""", (sid,))
    chosen = []
    for i in range(min(3, session['goal'] - session['prepared'])):
        prefer = 'opportunity' if round((session['prepared']+i+1)*.3) > opportunities else 'relationship'
        best = max((r for r in pool if count[r['employer']] < 3),
                   key=lambda r: r['score'] + 7*(r['audience']==prefer) - 3*count[r['employer']],default=None)
        if not best:
            break
        chosen.append(best['url'])
        pool.remove(best)
        count[best['employer']] += 1
        opportunities += best['audience'] == 'opportunity'
    return chosen


def validate_drafts(data):
    for key, width in [('initial',4000),('followup',4000),('linkedin',200),('subject',200)]:
        value = data.get(key,'')
        required = key in ('initial','followup') or (key=='subject' and data.get('method')=='email') or (
            key=='linkedin' and data.get('method')=='connect')
        if not isinstance(value,str) or len(value)>width or (required and not value.strip()):
            raise ValueError('Incomplete or oversized outreach draft.')
        if key=='subject' and ('\n' in value or '\r' in value):
            raise ValueError('Use a single line for the subject.')


def publish(db, current, candidate):
    from ..contact_email import EMAIL, PERSONAL, GENERIC
    email = candidate.get('email_contact')
    method = candidate.get('method')
    if method not in METHODS or not 55 <= candidate['score'] <= 100 or not candidate.get('why'):
        raise ValueError('No qualifying match with a contact method.')
    if not candidate.get('sources') or not candidate.get('role'):
        raise ValueError('No verified professional evidence.')
    validate_drafts(candidate)
    if method == 'email':
        address = (email or {}).get('address','').lower()
        if (not EMAIL.fullmatch(address) or address.split('@')[1] in PERSONAL or address.split('@')[0] in GENERIC
                or not email.get('source_url','').startswith('https://') or email.get('quote','').startswith('Hunter')):
            raise ValueError('No supported public professional email.')
    if duplicate(db, candidate):
        raise ValueError('Already linked to another contact.')
    stamp, pid = now(), uid()
    db.execute("""INSERT INTO person(id,name,role,company,url,reason,sources,created_at,updated_at)
                  VALUES(?,?,?,?,?,?,?,?,?)""",
               (pid, candidate['name'], candidate['role'], candidate['company'], candidate['url'],
                candidate['why'], dump(candidate['sources']), stamp, stamp))
    if method == 'email':
        db.execute("INSERT INTO contact_email VALUES(?,'found',?,?,?,?,?)",
                   (pid, address, email['source_url'],email.get('quote',''),stamp,stamp+30*86400))
    db.execute("""INSERT INTO network_pick(person_id,session_id,score,category,affiliations,method,audience,
                  why,initial,followup,subject,linkedin,created_at,updated_at,linkedin_method)
                  VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
               (pid,current['id'],candidate['score'],candidate['category'],dump(candidate['affiliations']),
                method,candidate['audience'],candidate['why'],candidate['initial'],candidate['followup'],
                candidate.get('subject',''),candidate.get('linkedin',''),stamp,stamp,candidate.get('linkedin_method','')))
    if current['replenishing']:
        db.execute('UPDATE network_pick SET replaced_by=? WHERE person_id=(SELECT k.person_id '+SKIPS+
                   ' ORDER BY k.updated_at LIMIT 1)',(pid,))


def complete(store, session, url, candidate=None, failure='', *, deferred=False, reachable=False):
    with store.connect(True) as db:
        current = _current(db, session)
        if not current or current['prepared'] >= current['goal']:
            return
        if not db.execute("""SELECT 1 FROM network_candidate WHERE url=? AND session_id=?
                             AND state='queued'""", (url, current['id'])).fetchone():
            return
        if not failure:
            publish(db, current, candidate)
        db.execute("UPDATE network_candidate SET state=?,error=?,info='{}' WHERE url=?",
                   ('deferred' if deferred else 'failed' if failure else 'ready', failure[:240], url))
        db.execute("""UPDATE network_session SET prepared=prepared+?,confirmed=confirmed+?,failed=failed+?
                      WHERE id=?""",(not failure,reachable or not failure,bool(failure),current['id']))


class Engine:
    """One service owner under the existing worker file lock. No job queue claims."""
    def __init__(self, store, ai, research, factory=None):
        self.store, self.ai, self.research = store, ai, research
        self.factory = factory
        self.wake = asyncio.Event()
        self.task = None

    def start(self):
        self.task = asyncio.create_task(self.loop())

    async def stop(self):
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task,return_exceptions=True)
            self.task = None

    def pipeline(self):
        if self.factory:return self.factory(self.store,self.ai,self.research)
        from .research import Pipeline
        return Pipeline(self.store,self.ai,self.research)

    def update(self, session, state, reason, delay=0):
        self.store.execute("""UPDATE network_session SET state=?,reason=?,available_at=?,interruptions=interruptions+?
                              WHERE id=? AND state='running' AND revision=?""",
                           (state,reason,now()+delay if delay else 0,bool(delay),session['id'],session['revision']))

    async def prepare(self, pipe, session, url):
        with self.store.snapshot_connection() as db:
            data = json.loads(db.execute("SELECT info FROM network_candidate WHERE url=?", (url,)).fetchone()[0])
            known = duplicate(db, data)
        try:
            if known:
                raise ValueError('Already linked to a contact.')
            result = await asyncio.wait_for(pipe.prepare(data),200)
            if profile(result['url']) != url:
                raise ValueError('Profile changed during research.')
            complete(self.store,session,url,dict(result,url=url))
        except ResearchUnavailable:
            complete(self.store,session,url,failure='Profile access restricted. Check research connections.',deferred=True)
        except ProviderUnavailable:
            raise
        except ValueError as exc:
            complete(self.store,session,url,failure=str(exc)[:240] or 'Could not verify this profile.',
                     reachable=url in getattr(pipe,'reachable',()))
        except TimeoutError:
            complete(self.store,session,url,failure='Research timed out.')
        except Exception as exc:
            complete(self.store,session,url,failure='Research failed (' + type(exc).__name__ + ').')

    async def step(self, pipe, session):
        remaining = session['goal'] - session['prepared']
        limit = max(session['goal']*4,12)
        if not remaining:
            self.update(session,'finished','')
            return
        if session['failed'] + session['prepared'] >= limit:
            self.update(session,'finished','Research limit reached. Only verified matches were kept.')
            return
        reserve = session['replenishing'] and not session['page'] and shortlist(self.store,session)
        if not reserve and session['page'] < pipe.pages:
            page = await asyncio.wait_for(pipe.discover(session['page']),125)
            ingest(self.store,session,page,getattr(pipe,'discovered_on_page',None))
            return
        selected = reserve or shortlist(self.store,session)
        if not selected:
            restricted = self.store.one("""SELECT 1 FROM network_candidate
                                           WHERE session_id=? AND state='deferred' LIMIT 1""",(session['id'],))
            self.update(session,'finished','Some profiles were inaccessible. Check research connections.'
                        if restricted else 'No more qualified, distinct people found in this search.')
            return
        results = await asyncio.gather(*(self.prepare(pipe,session,u) for u in selected),return_exceptions=True)
        for result in results:
            if isinstance(result,BaseException):
                raise result
        self.store.execute("""UPDATE network_session SET reason='',interruptions=0,available_at=0
                              WHERE id=? AND revision=?""",(session['id'],session['revision']))

    async def run(self, pipe, session):
        try:
            await self.step(pipe,session)
        except (TemporaryProviderError, TimeoutError) as exc:
            if session['interruptions'] < 2:
                delay = max(30*(2**session['interruptions']), math.ceil(getattr(exc,'retry_at',0)-now()))
                self.update(session,'running','Research provider is cooling down. Will retry automatically.',delay)
            else:
                self.update(session,'paused','Research service still unavailable. Resume when access returns.')
        except (ResearchUnavailable, ProviderUnavailable):
            self.update(session,'paused','Check research and model connections, then resume.')
        except Exception as exc:
            self.update(session,'paused','Search interrupted ('+type(exc).__name__+'). Progress saved.')

    async def loop(self):
        pipe = key = None
        while True:
            self.wake.clear()
            session = latest(self.store)
            if not session or session['state'] != 'running':
                pipe = key = None
                await self.wake.wait()
                continue
            delay = session['available_at']-now()
            if delay > 0:
                try:
                    await asyncio.wait_for(self.wake.wait(),delay)
                except TimeoutError:
                    pass
                continue
            if key != (session['id'],session['revision']):
                try:
                    pipe = self.pipeline()
                except Exception:
                    self.update(session,'paused','Research could not start. Check your connections.')
                    continue
                key = (session['id'],session['revision'])
            active = asyncio.create_task(self.run(pipe,session))
            signal = asyncio.create_task(self.wake.wait())
            try:
                await asyncio.wait((active,signal),return_when=asyncio.FIRST_COMPLETED)
            finally:
                for task in (active,signal):
                    if not task.done():
                        task.cancel()
                await asyncio.gather(active,signal,return_exceptions=True)

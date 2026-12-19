"""The proactive API has no delivery, application or paid-enrichment actions."""
import asyncio
import json

from ..providers import ProviderUnavailable
from ..research_access import ResearchUnavailable
from ..store import now
from . import conversations
from .sessions import change, latest, validate_drafts

SUMMARY = """p.id,p.name,p.company,p.role,k.score,k.category,k.affiliations,k.method,k.audience,
             k.session_id,s.status,s.due_at,k.updated_at"""
PEOPLE = """ FROM network_pick k JOIN person p ON p.id=k.person_id
              JOIN network_status s ON s.person_id=p.id """
SORT = {'score':'k.score DESC', 'name':'p.name COLLATE NOCASE', 'recent':'k.created_at DESC',
        'due':'s.due_at IS NULL,s.due_at'}
DRAFTS = {'initial','followup','subject','linkedin'}


def overview(store, search='', affiliation='', category='', method='', status='', session='',
             sort='score', offset=0, limit=50):
    if sort not in SORT or not 0 <= offset or not 1 <= limit <= 100 or len(search)>200:
        raise ValueError('Check list filters and page size.')
    clauses, args = [], []
    for value, sql in ((session,'k.session_id=?'),(method,'k.method=?'),(category,'k.category=?'),
                       (affiliation,'EXISTS(SELECT 1 FROM json_each(k.affiliations) WHERE value=?)'),
                       (search.strip(),'instr(lower(p.name||\' \'||p.role||\' \'||p.company),lower(?))>0')):
        if value:
            clauses.append(sql)
            args.append(value)
    unfiltered = not clauses and not status
    if not status:
        clauses.append("s.status NOT IN ('skipped','closed')")
    elif status=='due':
        clauses.append("s.due_at<=?")
        args.append(now())
    elif status!='all':
        clauses.append("s.status=?")
        args.append(status)
    query = PEOPLE + (' WHERE '+' AND '.join(clauses) if clauses else '')
    with store.read_snapshot():
        items = store.rows('SELECT '+SUMMARY+query+' ORDER BY '+SORT[sort]+',k.person_id LIMIT ? OFFSET ?',
                           (*args,limit,offset))
        for item in items:
            item['affiliations'] = json.loads(item['affiliations'])
        stats = conversations.analytics(store)
        active = stats.pop('active')
        return {
            'items':items,'total':active if unfiltered else store.one('SELECT count(*) n'+query,args)['n'],
            'session':latest(store),
            'sessions':store.rows('SELECT id,created_at,goal FROM network_session ORDER BY created_at DESC'),
            'categories':[r['category'] for r in store.rows('SELECT DISTINCT category FROM network_pick ORDER BY category')],
            'affiliations':[r['value'] for r in store.rows('SELECT DISTINCT value FROM network_pick,json_each(affiliations) ORDER BY value')],
            'replenish':stats.pop('replenish'),'due':stats.pop('due'),'analytics':stats
        }


def detail(store, pid):
    with store.read_snapshot():
        person = store.one('SELECT '+SUMMARY+''',p.url,p.sources,p.notes,k.why,k.initial,k.followup,k.subject,k.linkedin,
                              k.created_at,k.linkedin_method '''+PEOPLE+' WHERE k.person_id=?',(pid,))
        if not person:
            raise ValueError('Choose a prepared networking contact.')
        for key in ('sources','affiliations'):
            person[key] = json.loads(person[key])
        person['email_contact'] = store.one("""SELECT address,source_url,quote,checked_at FROM contact_email
                                             WHERE person_id=? AND state='found' AND quote NOT LIKE 'Hunter · %'""",(pid,))
        person['jobs'] = store.rows("""SELECT j.id,j.title,j.company FROM job_person l JOIN job j ON l.job_id=j.id
                                     WHERE l.person_id=? ORDER BY j.created_at DESC""",(pid,))
        person['history'] = conversations.history(store,pid)
        return person


def edit(store,pid,body):
    if not body or body.keys()-DRAFTS-{'notes','status','method','message','updated_at'}:
        raise ValueError('Use a draft, notes or a conversation update.')
    for key,value in body.items():
        if key!='updated_at' and (not isinstance(value,str) or len(value)>10000):
            raise ValueError('Enter text up to 10,000 characters.')
    if {'message','method'} & body.keys() and body.get('status') not in ('contacted','followed_up'):
        raise ValueError('Record an outreach date with the message.')
    with store.connect(True) as db:
        row = db.execute('SELECT * FROM network_pick WHERE person_id=?',(pid,)).fetchone()
        if not row:
            raise ValueError('Choose a prepared networking contact.')
        if 'updated_at' in body and row['updated_at'] != body['updated_at']:
            raise ValueError('This contact changed. Reopen it to see the latest draft.')
        if DRAFTS & body.keys():
            data = {**row,**{k:body[k] for k in DRAFTS & body.keys()}}
            validate_drafts(data)
            db.execute("""UPDATE network_pick SET initial=:initial,followup=:followup,
                          subject=:subject,linkedin=:linkedin WHERE person_id=:person_id""",data)
        if 'notes' in body:
            db.execute('UPDATE person SET notes=?,updated_at=? WHERE id=?',(body['notes'],now(),pid))
        if 'status' in body:
            conversations.record(db,pid,body['status'],body.get('method',''),body.get('message',''),body.get('subject',''))
        db.execute('UPDATE network_pick SET updated_at=? WHERE person_id=?',(now(),pid))
    return detail(store,pid)


def install(app,store,engine):
    refreshing = set()

    @app.get('/api/networking')
    def listing(search:str='',affiliation:str='',category:str='',method:str='',status:str='',
                session:str='',sort:str='score',offset:int=0,limit:int=50):
        return overview(store,search,affiliation,category,method,status,session,sort,offset,limit)

    @app.post('/api/networking/session')
    async def command(body:dict):
        result = change(store,body.get('action'))
        engine.wake.set()
        return result

    @app.get('/api/networking/{pid}')
    def contact(pid:str):
        return detail(store,pid)

    @app.patch('/api/networking/{pid}')
    def update(pid:str,body:dict):
        return edit(store,pid,body)

    @app.post('/api/networking/{pid}/regenerate')
    async def regenerate(pid:str):
        person = detail(store,pid)
        if person['status']!='ready' or pid in refreshing:
            raise ValueError('Only an unsent introduction can be regenerated once at a time.')
        refreshing.add(pid)
        try:
            drafts = await asyncio.wait_for(engine.pipeline().regenerate(person),150)
            return edit(store,pid,{**{k:drafts.get(k,'') for k in DRAFTS},'updated_at':person['updated_at']})
        except (ProviderUnavailable,ResearchUnavailable,TimeoutError):
            raise ValueError('Drafting unavailable. Your saved messages are unchanged.') from None
        finally:
            refreshing.discard(pid)

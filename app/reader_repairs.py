"""Bounded repairs of enabled readers using the approved fixed template."""
import asyncio
import json
from . import generated_readers as readers
from .store import dump, now, uid

CHECKS={'two_job_details','employer_match','repeat_read','cross_host_isolation'}


class RepairChanged(RuntimeError):
    pass


def permitted_values(values):
    if (values.get('reader_repairs_enabled') is False or
            (values.get('preferences') or {}).get('paused',True) or
            (values.get('application_drain') or {}).get('enabled')):
        return False
    return not values.get('daily_sessions') or bool(values.get('batch') and values['batch']['state']=='searching')


def permitted(store):
    return permitted_values(controls(store))


def key(source_id):
    return 'reader_repair:'+source_id


def transaction_controls(con):
    names=('preferences','application_drain','reader_repairs_enabled','daily_sessions')
    values={name:json.loads(row[0]) if (row:=con.execute('SELECT value FROM setting WHERE key=?',(name,)).fetchone()) else None for name in names}
    batch=con.execute("SELECT id,state FROM daily_batch WHERE state!='finished'").fetchone()
    values['batch']=dict(batch) if batch else None
    return values


def controls(store):
    with store.connect() as con:return transaction_controls(con)


def blocked(state,stamp):
    if state.get('revision')==readers.PARSER_REVISION:
        if state.get('attempts',0)>=3 or state.get('state') in ('unavailable','rolled_back'):return True
        if state.get('state')=='checking':
            return state.get('lease_until',state.get('next_attempt',0))>stamp
    return state.get('next_attempt',0)>stamp


def schedule(store):
    if not permitted(store):return 0
    count=0
    for source in store.rows("SELECT * FROM source WHERE enabled=1 AND kind='generated' ORDER BY id"):
        try:readers.validate(json.loads(source['locator']))
        except (ValueError,TypeError):continue
        if not source['last_error'] and not readers.stopped(store,source):continue
        state=store.get(key(source['id']),{})
        if blocked(state,now()):continue
        store.enqueue('reader_repair',payload={'source_id':source['id']},priority=60);count+=1
    return count


def evidence(store,name,value):
    folder=store.root/'evidence'/'reader-repairs';folder.mkdir(mode=0o700,exist_ok=True)
    path=folder/name
    with path.open('x') as stream:stream.write(dump(value))
    path.chmod(0o600)
    return str(path.relative_to(store.root))


def checked_candidate(program):
    readers.validate(program)
    tests=program.get('tests',{})
    if not CHECKS<=set(tests.get('checks',[])) or len(set(tests.get('sample_urls',[])))!=2:
        raise ValueError('Reader repair lacks independent validation evidence')
    return program


async def repair(store,source_id):
    if not permitted(store):return {'state':'paused'}
    source=store.one("SELECT * FROM source WHERE id=? AND kind='generated' AND enabled=1",(source_id,))
    if not source:return {'state':'ineligible'}
    original=readers.validate(json.loads(source['locator']))
    previous=store.get(key(source_id),{})
    attempts=previous.get('attempts',0)+1 if previous.get('revision')==readers.PARSER_REVISION else 1
    if attempts>3 or blocked(previous,now()):return {'state':'cooldown'}
    snapshot=controls(store);stamp=now();ident=uid()
    reservation={'state':'checking','revision':readers.PARSER_REVISION,'attempts':attempts,
                 'next_attempt':stamp+86400,'lease_until':stamp+120,'evidence_id':ident}
    old_attempt=store.get(readers.attempt_key(source['name'],original['board']),{})
    rollback_path=evidence(store,ident+'-previous.json',{'source':source,'attempt':old_attempt})
    with store.connect(True) as con:
        row=con.execute('SELECT value FROM setting WHERE key=?',(key(source_id),)).fetchone()
        if (json.loads(row[0]) if row else {})!=previous:return {'state':'superseded'}
        con.execute("INSERT INTO setting VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (key(source_id),dump(reservation)))
    candidate_locator=None
    try:
        program=checked_candidate(await asyncio.wait_for(readers.build(source['name'],original['board']),65))
        program['tests']['parser_revision']=readers.PARSER_REVISION
        candidate_locator=dump(program)
        if controls(store)!=snapshot or not permitted(store):raise RepairChanged('Controls changed before runtime validation')
        jobs=await asyncio.wait_for(readers.fetch_jobs({**source,'locator':candidate_locator,'validation_limit':2}),35)
        if len(jobs)!=2:raise ValueError('Reader candidate runtime check failed')
        candidate_path=evidence(store,ident+'-candidate.json',{'program':program,'rollback':rollback_path})
        with store.connect(True) as con:
            current=con.execute('SELECT * FROM source WHERE id=?',(source_id,)).fetchone()
            current_controls=transaction_controls(con)
            lease=con.execute('SELECT value FROM setting WHERE key=?',(key(source_id),)).fetchone()
            owned=bool(lease and json.loads(lease[0])==reservation)
            if (not owned or not current or not current['enabled'] or current['kind']!='generated' or
                    current['locator']!=source['locator'] or current_controls!=snapshot or not permitted_values(current_controls)):
                raise RepairChanged('Reader or controls changed before promotion')
            con.execute("UPDATE source SET locator=?,last_error=NULL WHERE id=?",(candidate_locator,source_id))
            con.execute("INSERT INTO setting VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (readers.attempt_key(source['name'],original['board']),
                 dump({'state':'validated','attempts':0,'next_attempt':stamp+86400,'artifact':candidate_path})))
            record={**reservation,'state':'validated','candidate':candidate_path,'rollback':rollback_path}
            con.execute("INSERT INTO setting VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                        (key(source_id),dump(record)))
            con.execute('INSERT INTO event VALUES(?,?,?,?,?,?)',
                        (uid(),None,'reader_repaired','Generated reader repaired and rechecked.',
                         dump({'source_id':source_id,'artifact':candidate_path,'rollback':rollback_path}),now()))
        return record
    except BaseException as error:
        state='interrupted' if isinstance(error,asyncio.CancelledError) else 'unavailable' if isinstance(error,ValueError) else 'retry'
        record={**reservation,'state':state,'rollback':rollback_path,'error':type(error).__name__}
        evidence(store,ident+'-result.json',record)
        with store.connect(True) as con:
            current=con.execute('SELECT value FROM setting WHERE key=?',(key(source_id),)).fetchone()
            if current and json.loads(current[0]).get('evidence_id')==ident:
                con.execute('UPDATE setting SET value=? WHERE key=?',(dump(record),key(source_id)))
            else:record['state']='superseded'
        message='Generated reader repair stopped before promotion; source edits retained.'
        store.event('reader_repair_failed',message,
                    details={'source_id':source_id,'state':state,'rollback':rollback_path})
        if isinstance(error,asyncio.CancelledError):raise
        return record


def rollback(store,source_id):
    record=store.get(key(source_id),{})
    if record.get('state')!='validated':return False
    folder=(store.root/'evidence'/'reader-repairs').resolve()
    def read(relative):
        path=(store.root/relative).resolve()
        if path.parent!=folder:raise ValueError('Invalid reader repair evidence path')
        return json.loads(path.read_text())
    prior=read(record['rollback']);candidate=read(record['candidate'])
    readers.validate(json.loads(prior['source']['locator']))
    expected=dump(checked_candidate(candidate['program']))
    original=prior['source'];restored=False
    with store.connect(True) as con:
        restored=bool(con.execute("UPDATE source SET locator=?,last_error=? WHERE id=? AND kind='generated' AND locator=?",
            (original['locator'],original['last_error'],source_id,expected)).rowcount)
        if restored:
            con.execute("INSERT INTO setting VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (readers.attempt_key(original['name'],json.loads(original['locator'])['board']),dump(prior['attempt'])))
            con.execute("UPDATE setting SET value=? WHERE key=?",
                        (dump({**record,'state':'rolled_back','rolled_back_at':now()}),key(source_id)))
    if restored:
        store.event('reader_rolled_back','Generated reader restored its previous validated template.',
                    details={'source_id':source_id,'rollback':record['rollback']})
    return restored

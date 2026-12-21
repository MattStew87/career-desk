"""Explicit signed-in grading evaluation through temporary daily-session workers."""
import argparse
import copy
import asyncio
import hashlib
import json
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from app import discovery,sessions
from app.profile import Profile
from app.providers import AI
from app.sessions.engine import tick
from app.worker import Worker
from tools.replay.opportunities import configure
from tools.replay.metrics import classification
from tools.grading_pilot import token_scorecard,unreachable_target


def fixture(case):
    key=hashlib.sha256(case['id'].encode()).hexdigest()[:12]
    values={name:case[name] for name in ('title','description','location','salary_max')}
    values.update(company='Example Works '+key,url='https://openings.example.test/'+key,
                  apply_url='https://openings.example.test/'+key,external_key='fixture:'+key,
                  source='fixture',status='discovered',salary_min=case.get('salary_min'),
                  salary_period=case.get('salary_period','year'),currency=case.get('currency','USD'))
    return values


def load_evidence(store,evidence,snapshot=None):
    if snapshot is None:
        documents=[{'id':'synthetic-candidate','text':evidence,'sha256':'synthetic-only'}]
    else:
        documents=snapshot['documents']
        profile=store.get('profile');profile['email']='candidate@example.test';store.set('profile',profile)
    for document in documents:
        relative='documents/'+document['id']+'.pdf'
        if snapshot is not None:(store.root/relative).write_bytes(b'%PDF-1.0\nBenchmark-only placeholder; no applications permitted.\n')
        store.execute('INSERT INTO document(id,name,kind,path,text,sha256,created_at,email,approved,purpose) VALUES(?,?,?,?,?,?,?,?,?,?)',
            (document['id'],'approved-snapshot.pdf','pdf',relative,document['text'],document['sha256'],1,
             'candidate@example.test' if snapshot is not None else '',1,'resume'))
    if snapshot is not None:
        for row in snapshot.get('library',[]):
            if row['state']!='verified':raise ValueError('Benchmark library facts must be verified')
            store.execute('INSERT INTO evidence(id,category,text,source,state,updated_at) VALUES(?,?,?,?,?,?)',
                (row['id'],row['category'],row['text'],row['source'],'verified',1))
        store.set('resume_pair',snapshot['resume_pair'])
        for answer in snapshot['answers']:
            store.execute('INSERT INTO answer(id,question,answer,source,updated_at) VALUES(?,?,?,?,?)',
                (answer['id'],answer['question'],answer['answer'],answer['source'],1))


async def chunk(cases,evidence,batched,profile=None,snapshot=None,decision_only=False):
    rows=[];usage=[];errors=[];raw_calls=[]
    with TemporaryDirectory(prefix='career-evaluation-') as folder:
        store=configure(folder)
        if profile is not None:store.set('profile',Profile(**profile).model_dump())
        load_evidence(store,evidence,snapshot)
        sessions.action(store,'start',{'id':None})
        scan=store.claim(('scan',));store.finish(scan['id'])
        store.set('batch_grading_enabled',batched)
        store.set('grading_decision_only_enabled',decision_only)
        mapping={}
        for case in cases:
            job=fixture(case)
            accepted,counts=discovery._screen([job],store.get('profile'),True)
            if not accepted:
                rows.append({'id':case['id'],'expected':case['eligible'],'observed':False,
                             'error':None,'phase':'local_screen','screen':counts,'fit':{}})
                continue
            jid,_=store.upsert_job(job);mapping[jid]=case
            store.enqueue('evaluate',jid)
        ai=AI(store);original_decide=ai.decide
        async def record_decision(*args,**kwargs):
            response=await original_decide(*args,**kwargs)
            ids=kwargs.get('evaluation_ids') or ([args[4]] if len(args)>4 and args[4] else [])
            raw_calls.append({'purpose':args[0],'case_ids':[mapping[ident]['id'] for ident in ids],
                              'evaluation_ids':ids,'response':copy.deepcopy(response)})
            return response
        ai.decide=record_decision
        worker=Worker(store,ai,None,None,None);tasks=[]
        try:
            if mapping:
                status=await asyncio.wait_for(ai.codex.status(),30)
                if not status['connected']:raise RuntimeError('Approved signed-in provider unavailable')
                tasks=[asyncio.create_task(worker.loop(('evaluate',))) for _ in range(3)]
                deadline=time.monotonic()+max(240,len(mapping)*45)
                while time.monotonic()<deadline:
                    tick(store)
                    pending=store.one("SELECT count(*) n FROM run WHERE kind='evaluate' AND state IN ('queued','running','staged')")['n']
                    if not pending:break
                    if store.get('provider_cooldown'):raise RuntimeError('Approved provider backoff')
                    # Only the temporary benchmark skips waiting between bounded retries.
                    store.execute("UPDATE run SET available_at=0 WHERE kind='evaluate' AND state='queued'")
                    await asyncio.sleep(.05)
                else:raise TimeoutError('Evaluation exceeded its bounded runtime')
        except Exception as error:
            errors.append(type(error).__name__+': '+str(error)[:160])
        finally:
            for task in tasks:task.cancel()
            await asyncio.gather(*tasks,return_exceptions=True)
            await ai.codex.close()
        for jid,case in mapping.items():
            job=store.job(jid);fit=job['fit']
            error=None if isinstance(fit.get('score'),(int,float)) else 'No completed grading decision'
            rows.append({'id':case['id'],'expected':case['eligible'],'observed':fit.get('decision') in ('match','review') and fit.get('score',0)>=60,
                         'error':error,'phase':'grading','fit':fit})
        usage=store.rows("SELECT u.*,d.details,d.cached_tokens,d.reasoning_tokens,d.outcome FROM usage u LEFT JOIN usage_detail d ON d.usage_id=u.id ORDER BY created_at,u.id")
        assert not store.one("SELECT count(*) n FROM run WHERE kind='apply'")['n']
        assert not store.one("SELECT count(*) n FROM job WHERE submission_state!='none' OR applied_at IS NOT NULL")['n']
        assert not store.one('SELECT count(*) n FROM delivery')['n']
    return rows,usage,errors,raw_calls


def qualification_rows(rows):
    """Report qualification separately while preserving every retained review."""
    return [{**row,'expected':row.get('expected_qualification','supported' if row.get('expected',False) else 'unsupported')=='supported',
             'observed':bool(row['observed'] and all(
        gate.get('status') in ('supported','transferable')
        for gate in row['fit'].get('eligibility',[])
        if gate.get('kind') in ('essential','level')))} for row in rows]


async def evaluate(cases,evidence,batched=True,complete=False,profile=None,snapshot=None,decision_only=False):
    rows=[];calls=[];errors=[];raw_calls=[];started=time.monotonic()
    positive_population=sum(case['eligible'] for case in cases)
    reconciled=all('expected_qualification' in case for case in cases)
    for offset in range(0,len(cases),32):
        part,usage,failed,raw=await chunk(cases[offset:offset+32],evidence,batched,profile,snapshot,decision_only)
        rows.extend(part);calls.extend(usage);errors.extend(failed);raw_calls.extend(raw)
        partial=classification(rows)
        print(json.dumps({'processed':len(rows),'population':len(cases),'accuracy':partial,
                          'tokens':token_scorecard(calls)}),flush=True)
        if errors or (not complete and not reconciled and positive_population and unreachable_target(rows,positive_population)):
            break
    seen={row['id'] for row in rows}
    complete_population=len(rows)==len(cases)
    if not complete_population:
        rows.extend({'id':case['id'],'expected':case['eligible'],'observed':False,
                     'error':'Evaluation stopped before this case','phase':'unprocessed','fit':{}}
                    for case in cases if case['id'] not in seen)
    labels={case['id']:case.get('expected_qualification') for case in cases}
    for row in rows:
        if labels[row['id']] is not None:row['expected_qualification']=labels[row['id']]
    accuracy=classification(rows);qualified=classification(qualification_rows(rows));tokens=token_scorecard(calls)
    unsafe_matches=sum(row['fit'].get('decision')=='match' and any(
        gate.get('kind') in ('essential','level') and gate.get('status') in ('unknown','conflict')
        for gate in row['fit'].get('eligibility',[])) for row in rows)
    primary=qualified if reconciled else accuracy
    unknown_rows=[row for row in rows if row.get('expected_qualification')=='unknown']
    unknown_reviewed=sum(row['observed'] and row['fit'].get('decision')=='review' for row in unknown_rows)
    unknown_qualified=sum(row['observed'] for row in qualification_rows(unknown_rows))
    qualification_population={kind:sum(row.get('expected_qualification')==kind for row in rows) for kind in ('supported','unsupported','unknown')}
    accepted=(complete_population and not errors and unknown_reviewed==len(unknown_rows) and not unknown_qualified and not primary['unresolved'] and
              tokens['token_target_met'] and not unsafe_matches and
              primary['precision']['rate'] is not None and primary['precision']['rate']>=.95 and
              primary['recall']['rate'] is not None and primary['recall']['rate']>=.95)
    return {'population':len(cases),'complete_population':complete_population,'batched':batched,'decision_only':decision_only,
            'accuracy':accuracy,'qualification_accuracy':qualified,'qualification_population':qualification_population,'unknown_reviewed':unknown_reviewed,'unknown_qualified':unknown_qualified,'tokens':tokens,'unsafe_automatic_matches':unsafe_matches,
            'errors':errors,'acceptance':accepted,'seconds':round(time.monotonic()-started,2),
            'rows':rows,'usage':calls,'raw_model_calls':raw_calls,'production_activation':False}


async def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--corpus',type=Path,required=True)
    parser.add_argument('--candidate-evidence',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--source-snapshot',type=Path,help='Private sanitized approved documents and user answers with original opaque source IDs')
    parser.add_argument('--profile',type=Path,help='Private approved policy snapshot for temporary store')
    parser.add_argument('--decision-only',action='store_true',help='Opt in to compact match-only Codex base instructions in temporary store')
    parser.add_argument('--single',action='store_true')
    parser.add_argument('--complete',action='store_true',help='Evaluate full corpus despite an unreachable accuracy target')
    args=parser.parse_args()
    cases=[json.loads(line) for line in args.corpus.read_text().splitlines() if line.strip()]
    if not cases or len({case['id'] for case in cases})!=len(cases) or any(type(case['eligible']) is not bool for case in cases):
        raise ValueError('Expected unique independently labelled cases')
    qualification=[case.get('expected_qualification') for case in cases]
    if any(value is not None for value in qualification) and any(value not in ('supported','unsupported','unknown') for value in qualification):
        raise ValueError('Every reconciled case needs an explicit three-state qualification label')
    profile=json.loads(args.profile.read_text()) if args.profile else None
    if profile is not None:profile=Profile(**profile).model_dump()
    snapshot=json.loads(args.source_snapshot.read_text()) if args.source_snapshot else None
    args.output.mkdir(mode=0o700,parents=True,exist_ok=False)
    report=await evaluate(cases,args.candidate_evidence.read_text(),not args.single,args.complete,profile,snapshot,args.decision_only)
    if args.source_snapshot:report['source_snapshot_sha256']=hashlib.sha256(args.source_snapshot.read_bytes()).hexdigest()
    if args.profile:report['profile_sha256']=hashlib.sha256(args.profile.read_bytes()).hexdigest()
    report['corpus_sha256']=hashlib.sha256(args.corpus.read_bytes()).hexdigest()
    report['evidence_sha256']=hashlib.sha256(args.candidate_evidence.read_bytes()).hexdigest()
    report['limitation']='Synthetic corpus measures these scenarios, not universal accuracy or real employer outcomes.'
    path=args.output/'report.json';path.write_text(json.dumps(report,indent=2)+'\n');path.chmod(0o600)
    print(json.dumps({key:report[key] for key in ('population','complete_population','accuracy','qualification_accuracy','tokens','unsafe_automatic_matches','errors','acceptance','seconds')}),flush=True)
    return int(not report['acceptance'])


if __name__=='__main__':
    raise SystemExit(asyncio.run(main()))

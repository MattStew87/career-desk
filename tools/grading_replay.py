"""Replay all captured post-controller fits without making model calls."""
import argparse
import asyncio
import copy
import hashlib
import inspect
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from app import discovery,knowledge,matching,sessions
from app.profile import Profile
from tools.grading_evaluation import fixture,load_evidence,qualification_rows
from tools.grading_pilot import token_scorecard
from tools.replay.metrics import classification
from tools.replay.opportunities import configure


def digest(path):return hashlib.sha256(path.read_bytes()).hexdigest()


async def replay(recorded,corpus,profile_path,snapshot_path,functions_path):
    original=json.loads(recorded.read_text());cases=[json.loads(line) for line in corpus.read_text().splitlines() if line.strip()]
    if not original['complete_population'] or original['errors']:raise ValueError('Original model run must be complete and error-free')
    for key,path in [('corpus_sha256',corpus),('profile_sha256',profile_path),('source_snapshot_sha256',snapshot_path)]:
        if original[key]!=digest(path):raise ValueError('Frozen input hash differs')
    old_functions=json.loads(functions_path.read_text())
    functions={name:hashlib.sha256(inspect.getsource(fn).encode()).hexdigest() for name,fn in [('prepare_grade',matching.prepare_grade),('knowledge_index',knowledge.index),('experience_facts',knowledge.experience_facts)]}
    if old_functions!=functions:raise ValueError('Model input preparation changed after the recorded run')
    old={row['id']:row for row in original['rows']}
    if set(old)!={case['id'] for case in cases} or len(old)!=len(cases):raise ValueError('Replay must contain every frozen case exactly once')
    rows=[];not_idempotent=[]
    with TemporaryDirectory(prefix='career-controller-replay-') as root:
        store=configure(root);store.set('profile',Profile(**json.loads(profile_path.read_text())).model_dump())
        load_evidence(store,'',json.loads(snapshot_path.read_text()));profile=store.get('profile')
        sessions.action(store,'start',{'id':None})
        scan=store.claim(('scan',));store.finish(scan['id'])
        store.set('batch_grading_enabled',True);store.set('grading_decision_only_enabled',True)
        for case in cases:
            posting=fixture(case);accepted,counts=discovery._screen([posting],profile,True)
            if not accepted:
                row={'id':case['id'],'expected':case['eligible'],'expected_qualification':case['expected_qualification'],'observed':False,'phase':'local_screen','screen':counts,'error':None,'fit':{}}
            else:
                previous=old[case['id']]
                if previous['phase']!='grading' or not previous['fit']:raise ValueError('An AI-evaluated case lacks a captured fit')
                jid,_=store.upsert_job(posting);job=store.job(jid)
                request=await matching.prepare_grade(store,job,profile,defer_networking=True)
                fit=matching.finish_grade(store,copy.deepcopy(previous['fit']),job,profile,request,job_id=jid)
                repeated=matching.finish_grade(store,copy.deepcopy(fit),job,profile,request,job_id=jid)
                if fit!=repeated:not_idempotent.append(case['id'])
                row={'id':case['id'],'expected':case['eligible'],'expected_qualification':case['expected_qualification'],'observed':fit['decision'] in ('match','review') and fit['score']>=60,'phase':'post_controller_replay','error':None,'fit':fit}
            rows.append(row)
        assert not store.one("SELECT count(*) n FROM run WHERE kind='apply'")['n']
        assert not store.one('SELECT count(*) n FROM delivery')['n']
    qualified=classification(qualification_rows(rows));retention=classification(rows)
    unknown=[row for row in rows if row['expected_qualification']=='unknown']
    unknown_reviewed=sum(row['observed'] and row['fit'].get('decision')=='review' for row in unknown)
    unknown_qualified=sum(row['observed'] for row in qualification_rows(unknown))
    unsafe=sum(row['fit'].get('decision')=='match' and any(g.get('kind') in ('essential','level') and g.get('status') in ('unknown','conflict') for g in row['fit'].get('eligibility',[])) for row in rows)
    tokens=token_scorecard(original['usage'])
    passed=(qualified['precision']['rate'] is not None and qualified['precision']['rate']>=.95 and qualified['recall']['rate'] is not None and qualified['recall']['rate']>=.95 and not qualified['unresolved'] and unknown_reviewed==len(unknown) and not unknown_qualified and not unsafe and not not_idempotent and tokens['token_target_met'])
    return {'method':'post-controller fit replay; original raw provider JSON was not retained','population':len(cases),'complete_population':True,'new_model_calls':0,'original_report_sha256':digest(recorded),'model_input_functions_unchanged':True,'original_usage':original['usage'],'tokens':tokens,'qualification_accuracy':qualified,'retention_accuracy':retention,'unknown_reviewed':unknown_reviewed,'unknown_qualified':unknown_qualified,'unsafe_automatic_matches':unsafe,'not_idempotent':not_idempotent,'acceptance':passed,'rows':rows,'production_activation':False}


async def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('recorded','corpus','profile','source-snapshot','input-functions','output'):parser.add_argument('--'+name,type=Path,required=True)
    args=parser.parse_args();args.output.mkdir(mode=0o700,parents=True,exist_ok=False)
    report=await replay(args.recorded,args.corpus,args.profile,args.source_snapshot,args.input_functions)
    path=args.output/'report.json';path.write_text(json.dumps(report,indent=2)+'\n');path.chmod(0o600)
    print(json.dumps({key:value for key,value in report.items() if key not in ('rows','original_usage')}),flush=True)
    return int(not report['acceptance'])


if __name__=='__main__':raise SystemExit(asyncio.run(main()))

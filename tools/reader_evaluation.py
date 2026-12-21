"""Prepare validated reader artifacts using public reads and a read-only database."""
import argparse
import asyncio
import json
import re
import sqlite3
from collections import Counter,defaultdict
from pathlib import Path
from urllib.parse import urlsplit
from app import generated_readers
from app.company_boards import normalized
from app.reader_repairs import checked_candidate


def inventory(database,include_company_checks=False):
    targets={};invalid=0;readers=set();adapters=set()
    with sqlite3.connect(database.resolve().as_uri()+'?mode=ro',uri=True) as con:
        con.execute('PRAGMA query_only=ON')
        for value, in con.execute("SELECT value FROM setting WHERE key LIKE 'reader_attempt:%'"):
            try:row=json.loads(value)
            except (ValueError,TypeError):invalid+=1;continue
            if not isinstance(row,dict):invalid+=1;continue
            if row.get('state') not in ('unavailable','interrupted','failed','exhausted'):continue
            company,board=row.get('company'),row.get('board')
            if isinstance(company,str) and isinstance(board,str) and board.startswith('https://'):
                key=normalized(company);readers.add(key);targets[key]=(company,board)
        if include_company_checks:
            saved=con.execute("SELECT value FROM setting WHERE key='company_board_checks'").fetchone()
            try:checks=json.loads(saved[0]) if saved else {}
            except (ValueError,TypeError):checks={};invalid+=1
            if not isinstance(checks,dict):checks={};invalid+=1
            for company,row in checks.items():
                if not isinstance(row,dict) or (row.get('state')!='needs_adapter' and row.get('status')!='needs_adapter'):continue
                key=normalized(company);adapters.add(key)
                if key in targets:continue
                checked=row.get('checked_urls',[])
                if not isinstance(checked,list):invalid+=1;continue
                urls=[u for u in checked if isinstance(u,str) and u.startswith('https://')]
                def rank(url):
                    try:p=urlsplit(url)
                    except ValueError:return (3,len(url))
                    board=bool(re.search(r'/(?:careers?|jobs?|opportunities)(?:\.html)?/?$',p.path,re.I))
                    root=p.path in ('','/') and not p.query
                    career_host=bool(re.match(r'(?:jobs|careers)\.',p.hostname or ''))
                    return (0 if board or (root and career_host) else 1 if root else 2,len(url))
                if urls:targets[key]=(company,min(urls,key=rank))
    return sorted(targets.values()),{'reader_history_companies':len(readers),
        'adapter_history_companies':len(adapters),'overlap_companies':len(readers&adapters),
        'unique_history_companies':len(readers|adapters),'history_without_stored_public_url':len((readers|adapters)-set(targets)),'invalid_history_rows':invalid}


async def official_feed(company,board):
    """Use the existing official-board resolver without its persistence path."""
    from app.company_boards import candidates_for
    from app.discovery import fetch_source
    missing={'kind':'generated','locator':json.dumps({'board':board})}
    candidates,_,_,_=await candidates_for(None,company,company,[],missing=missing,hints=[board])
    for source in list(candidates.values())[:3]:
        if source['kind'] not in ('greenhouse','ashby','lever','lever_eu'):continue
        jobs=await fetch_source({**source,'validation_limit':2})
        complete=[job for job in jobs if job.get('title') and len(job.get('description',''))>=200
                  and str(job.get('location','')).strip() and normalized(job.get('company',''))==normalized(company)]
        urls={job.get('url') for job in complete if isinstance(job.get('url'),str) and job['url'].startswith('https://')}
        if len(urls)>=2:return {'source':source,'sample_urls':sorted(urls)[:2],'complete_jobs':len(complete)}
    return None


async def evaluate(database,output,limit,include_company_checks=False,concurrency=1,resolve_official_feeds=False,companies=None):
    targets,counts=inventory(database,include_company_checks)
    if companies:
        selected={normalized(company) for company in companies}
        targets=[target for target in targets if normalized(target[0]) in selected]
    output.mkdir(mode=0o700,parents=True,exist_ok=False)
    rows=[];gate=asyncio.Semaphore(concurrency);hosts=defaultdict(asyncio.Lock)
    async def check(index,company,board):
        try:host=urlsplit(board).hostname or board
        except ValueError:host=board
        async with gate,hosts[host]:
            try:
                async with asyncio.timeout(65):
                    try:
                        program=checked_candidate(await generated_readers.build(company,board))
                        jobs=await generated_readers.fetch_jobs({'name':company,'locator':json.dumps(program),'validation_limit':2})
                        if len(jobs)!=2:raise ValueError('Reader runtime validation did not return two complete jobs')
                        plan={'program':program,'runtime_jobs':len(jobs),'method':'generated_template'}
                    except ValueError as error:
                        if not resolve_official_feeds or any(word in str(error).lower() for word in ('sign-in','verification','captcha','access denied')):raise
                        feed=await official_feed(company,board)
                        if not feed:raise error
                        plan={'feed':feed,'method':'official_native_feed'}
                row={'state':'validated','company':company,'board':board,**plan}
            except Exception as error:
                row={'state':'blocked','company':company,'board':board,'error':type(error).__name__,
                     'reason':str(error)[:240] if isinstance(error,ValueError) else 'Public validation incomplete'}
            path=output/(str(index+1)+'.json');path.write_text(json.dumps(row,indent=2)+'\n');path.chmod(0o600)
            rows.append(row)
            print(json.dumps({'checked':len(rows),'validated':sum(r['state']=='validated' for r in rows),
                              'blocked':sum(r['state']=='blocked' for r in rows),'source_changes':0}),flush=True)
    await asyncio.gather(*(check(index,company,board) for index,(company,board) in enumerate(targets[:limit])))
    summary={**counts,'eligible_failed_reader_targets':len(targets),'checked':len(rows),
             'validated':sum(r['state']=='validated' for r in rows),'source_changes':0,
             'blockers':dict(Counter(r['reason'] for r in rows if r['state']=='blocked'))}
    path=output/'summary.json';path.write_text(json.dumps(summary,indent=2)+'\n');path.chmod(0o600)
    return summary


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('database',type=Path)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--limit',type=int,choices=range(1,251),default=3)
    parser.add_argument('--include-company-checks',action='store_true')
    parser.add_argument('--resolve-official-feeds',action='store_true')
    parser.add_argument('--company',action='append',help='Limit to named companies already present in history')
    parser.add_argument('--concurrency',type=int,choices=(1,2),default=1)
    args=parser.parse_args()
    asyncio.run(evaluate(args.database,args.output,args.limit,args.include_company_checks,args.concurrency,args.resolve_official_feeds,args.company))


if __name__=='__main__':main()

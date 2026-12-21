"""Prepare validated reader artifacts using public reads and a read-only database."""
import argparse
import asyncio
import json
import sqlite3
from pathlib import Path
from app import generated_readers
from app.reader_repairs import checked_candidate


async def evaluate(database,output,limit):
    targets={};invalid=0
    with sqlite3.connect(database.resolve().as_uri()+'?mode=ro',uri=True) as con:
        con.execute('PRAGMA query_only=ON')
        for value, in con.execute("SELECT value FROM setting WHERE key LIKE 'reader_attempt:%'"):
            try:row=json.loads(value)
            except (ValueError,TypeError):invalid+=1;continue
            if not isinstance(row,dict):invalid+=1;continue
            if row.get('state') not in ('unavailable','failed','exhausted'):continue
            company,board=row.get('company'),row.get('board')
            if isinstance(company,str) and isinstance(board,str) and board.startswith('https://'):
                targets[company.casefold(),board]=(company,board)
    output.mkdir(mode=0o700,parents=True,exist_ok=False)
    rows=[]
    for index,(company,board) in enumerate(sorted(targets.values())[:limit]):
        try:
            program=checked_candidate(await asyncio.wait_for(generated_readers.build(company,board),65))
            row={'state':'validated','company':company,'board':board,'program':program}
        except Exception as error:
            row={'state':'blocked','company':company,'board':board,'error':type(error).__name__,
                 'reason':str(error)[:240] if isinstance(error,ValueError) else 'Public validation incomplete'}
        path=output/(str(index+1)+'.json');path.write_text(json.dumps(row,indent=2)+'\n');path.chmod(0o600)
        rows.append(row)
        print(json.dumps({'checked':len(rows),'validated':sum(r['state']=='validated' for r in rows),
                          'blocked':sum(r['state']=='blocked' for r in rows),'source_changes':0}),flush=True)
    summary={'eligible_failed_reader_targets':len(targets),'invalid_history_rows':invalid,'checked':len(rows),
             'validated':sum(r['state']=='validated' for r in rows),'source_changes':0}
    (output/'summary.json').write_text(json.dumps(summary,indent=2)+'\n')
    return summary


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('database',type=Path)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--limit',type=int,choices=range(1,101),default=3)
    args=parser.parse_args()
    asyncio.run(evaluate(args.database,args.output,args.limit))


if __name__=='__main__':main()

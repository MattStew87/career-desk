from __future__ import annotations

import argparse
import os
from pathlib import Path

import uvicorn

from app.api import create_app


if __name__=='__main__':
    parser=argparse.ArgumentParser(description='Career Desk on Pine')
    parser.add_argument('--port',type=int,default=8765)
    parser.add_argument('--data-dir',type=Path,default=Path(__file__).resolve().parent/'data')
    parser.add_argument('--no-worker',action='store_true')
    parser.add_argument('--no-bootstrap',action='store_true')
    args=parser.parse_args()
    args.data_dir=args.data_dir.resolve()
    temp=args.data_dir/'tmp';temp.mkdir(parents=True,exist_ok=True,mode=0o700)
    os.environ['TMPDIR']=str(temp)
    uvicorn.run(create_app(args.data_dir,run_worker=not args.no_worker,bootstrap=not args.no_bootstrap),host='127.0.0.1',port=args.port,access_log=False)

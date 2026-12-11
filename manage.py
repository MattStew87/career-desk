"""Local service control and owner maintenance."""
import argparse
import getpass
import secrets
import subprocess
from pathlib import Path

from app.api import password_hash
from app.store import Store


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('action',choices=['start','stop','status','reset-password','check'])
    parser.add_argument('--data-dir',type=Path,default=Path(__file__).resolve().parent/'data')
    args=parser.parse_args()
    if args.action in ('start','stop','status'):
        root=Path(__file__).resolve().parent
        if args.action=='start':
            if not (root/'dist/index.html').exists():raise SystemExit('Run npm run build first.')
            if subprocess.run(['systemctl','--user','is-active','--quiet','career-desk.service']).returncode==0:
                print('Career Desk is already running.');raise SystemExit(0)
            args.data_dir=args.data_dir.resolve();args.data_dir.mkdir(parents=True,exist_ok=True,mode=0o700)
            command=['systemd-run','--user','--unit=career-desk','--collect',
                '--property=Description=Career Desk dashboard and worker',
                '--property=WorkingDirectory='+str(root),'--property=Restart=on-failure',
                '--property=RestartSec=5','--property=UMask=0077','--property=KillMode=mixed',
                '--property=TimeoutStopSec=30','--setenv=PYTHONUNBUFFERED=1',
                str(root/'.venv/bin/python'),str(root/'server.py'),'--port','8765','--data-dir',str(args.data_dir)]
        else:command=['systemctl','--user',args.action,'career-desk.service','--no-pager']
        raise SystemExit(subprocess.run(command).returncode)
    store=Store(args.data_dir)
    if args.action=='reset-password':
        password=getpass.getpass('New dashboard password (12+ characters): ')
        if len(password)<12 or password!=getpass.getpass('Confirm password: '):raise SystemExit('Passwords must match and contain at least 12 characters.')
        salt=secrets.token_hex(16)
        store.secret('dashboard_password',{'salt':salt,'hash':password_hash(password,salt)})
        store.execute('DELETE FROM session')
        print('Dashboard password reset. All browser sessions were signed out.')
    else:
        with store.connect() as c: print('SQLite:',c.execute('PRAGMA integrity_check').fetchone()[0])
        print('Jobs:',store.one('SELECT count(*) n FROM job')['n'])
        print('Open tasks:',store.one("SELECT count(*) n FROM task WHERE state='open'")['n'])
        print('Applications paused:',store.get('preferences',{}).get('paused',True))

"""Offline migration. Run as python -m tools.daily_migration with the service stopped."""
from pathlib import Path
import argparse
import fcntl
import json
import sqlite3
import time
import os

from app.sessions.schema import activate
from app.store import Store
from app.workflow import GROUP_SQL


def snapshot(source, destination):
    if destination.exists():
        raise ValueError('Choose an unused snapshot name')
    with sqlite3.connect(source.as_uri()+'?mode=ro',uri=True) as src, sqlite3.connect(destination) as dst:
        src.backup(dst)
        assert dst.execute('PRAGMA integrity_check').fetchone()[0]=='ok'
    src.close()
    dst.close()


def verify(before, after):
    with sqlite3.connect(after.as_uri()+'?mode=ro',uri=True) as c:
        c.execute("ATTACH DATABASE ? AS old",(before.as_uri()+'?mode=ro',))
        for table in ('answer','answer_revision','job_document','document','draft','message','event',
                      'browser_session','job_person','person','source','evidence','networking_job'):
            if c.execute(f'SELECT * FROM old.{table} EXCEPT SELECT * FROM main.{table} LIMIT 1').fetchone():
                raise ValueError('History changed in '+table)
        fields=','.join(t[1] for t in c.execute('pragma table_info(job)') if t[1]!='archived')
        assert not c.execute(f'SELECT {fields} FROM old.job EXCEPT SELECT {fields} FROM main.job LIMIT 1').fetchone()
        assert not c.execute("""SELECT 1 FROM old.job o JOIN main.job j USING(id) WHERE o.archived<>j.archived
                             AND j.id NOT IN (SELECT job_id FROM retired_job)""").fetchone()
        assert not c.execute("""SELECT * FROM old.setting WHERE key!='profile'
                             EXCEPT SELECT * FROM main.setting LIMIT 1""").fetchone()
        old,new=[json.loads(c.execute(f"SELECT value FROM {db}.setting WHERE key='profile'").fetchone()[0]) for db in ('old','main')]
        print('Changed profile fields',sorted(k for k in new if old.get(k)!=new[k]))
        assert {k for k in new if old.get(k)!=new[k]} <= {'volume_mode','targets','secondary','review_roles','exclusions'}
        assert not c.execute('PRAGMA foreign_key_check').fetchone()
        assert c.execute('PRAGMA integrity_check').fetchone()[0]=='ok'
        print('Verified', c.execute('SELECT count(*) FROM job').fetchone()[0], 'jobs',
              c.execute(f'SELECT {GROUP_SQL} AS phase,count(*) FROM job j WHERE archived=0 GROUP BY phase').fetchall())


def migrate(root):
    root=root.resolve()
    if not (root/'career.sqlite3').is_file():
        raise ValueError('Database missing')
    with open(root/'worker.lock','a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        backup=root/'backups'/('before-daily-'+str(time.time_ns())+'.sqlite3')
        backup.parent.mkdir(exist_ok=True,mode=0o700)
        snapshot(root/'career.sqlite3',backup)
        print('Rollback snapshot',backup)
        store=Store(root)
        print('Retired',activate(store))
        verify(backup,store.path)
        assert activate(store)=={}


if __name__=='__main__':
    os.umask(0o077)
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory',type=Path)
    migrate(parser.parse_args().directory)

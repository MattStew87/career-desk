"""Finish a fixed, already graded queue without restarting discovery or scoring."""
import json
from .store import now, dump

KEY = 'application_drain'


def activate(store):
    with store.connect(True) as c:
        ids = [r['id'] for r in c.execute("SELECT id FROM job WHERE archived=0 AND status IN ('matched','queued','applying','needs_you') AND (json_extract(fit,'$.decision')='match' OR json_extract(fit,'$.manual_approved')=1)")]
        mode = {'enabled': True, 'job_ids': ids, 'started_at': now(), 'completed_at': None}
        c.execute('INSERT OR REPLACE INTO setting(key,value) VALUES(?,?)', (KEY, dump(mode)))
    store.event('worker', 'Finish already-graded applications only; discovery and grading stopped.', details={'jobs': len(ids)})
    return mode


def finish_if_idle(store):
    # Claim and completion share the same SQLite write lock: completion cannot
    # race a new application claim. Blocked jobs remain saved for the user.
    with store.connect(True) as c:
        row = c.execute('SELECT value FROM setting WHERE key=?', (KEY,)).fetchone()
        mode = json.loads(row['value']) if row else {}
        if not mode.get('enabled') or mode.get('completed_at'): return False
        ids = dump(mode['job_ids'])
        if c.execute("SELECT 1 FROM run WHERE kind='apply' AND state='running' LIMIT 1").fetchone(): return False
        if c.execute("""SELECT 1 FROM job j LEFT JOIN networking_job n ON n.job_id=j.id
            WHERE j.id IN (SELECT value FROM json_each(?)) AND j.archived=0 AND j.submission_state='none'
            AND coalesce(n.state,'released') IN ('released','no_contact')
            AND (j.status IN ('matched','queued','applying') OR (j.status='needs_you' AND EXISTS
                (SELECT 1 FROM run r WHERE r.job_id=j.id AND r.kind='apply' AND r.state='queued'))) LIMIT 1""", (ids,)).fetchone(): return False
        pref = c.execute("SELECT value FROM setting WHERE key='preferences'").fetchone()
        p = json.loads(pref['value']) if pref else {}
        p['paused'] = True
        mode['completed_at'] = now()
        c.execute('INSERT OR REPLACE INTO setting(key,value) VALUES(?,?)', ('preferences', dump(p)))
        c.execute('UPDATE setting SET value=? WHERE key=?', (dump(mode), KEY))
    store.event('worker', 'Already-graded queue finished. Applications paused; grading remains stopped.')
    return True

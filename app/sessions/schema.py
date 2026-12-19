"""Schema and explicit, one-time activation for daily batches."""

from ..store import dump, now
from ..workflow import GROUP_SQL

SCHEMA = """
CREATE TABLE IF NOT EXISTS daily_batch(
 id TEXT PRIMARY KEY, day TEXT NOT NULL, state TEXT NOT NULL
 CHECK(state IN ('searching','review','applying','finished')),
 started REAL NOT NULL, ended REAL, reason TEXT DEFAULT '', profile_version INTEGER NOT NULL);
CREATE UNIQUE INDEX IF NOT EXISTS single_open_batch ON daily_batch((1)) WHERE state!='finished';
CREATE TABLE IF NOT EXISTS batch_item(
 batch_id TEXT REFERENCES daily_batch, job_id TEXT REFERENCES job, position INTEGER,
 approved INTEGER NOT NULL DEFAULT 0, bonus REAL, date_source TEXT, PRIMARY KEY(batch_id,job_id));
CREATE INDEX IF NOT EXISTS previous_picks ON batch_item(job_id,position);
CREATE TABLE IF NOT EXISTS retired_job(
 job_id TEXT PRIMARY KEY REFERENCES job, original_key TEXT NOT NULL, previous_group TEXT NOT NULL,
 retired_at REAL NOT NULL, replacement TEXT UNIQUE REFERENCES job);
CREATE TABLE IF NOT EXISTS posting_identity(identity TEXT PRIMARY KEY, job_id TEXT NOT NULL REFERENCES job);
"""

def activate(store):
    """Run offline after snapshot. A repeat is always a no-op."""
    from ..roles import TARGETS, SECONDARY, EXCLUSIONS, ROLE_GUIDANCE, VERSION
    from . import identities
    with store.connect(True) as c:
        if c.execute("SELECT 1 FROM setting WHERE key='daily_sessions'").fetchone():
            return {}
        if any(c.execute(f"SELECT 1 FROM {table} WHERE state='running'").fetchone()
               for table in ('run','research_run')):
            raise ValueError('Wait for active work to finish')
        if store.get('application_drain',{}).get('enabled') or not store.get('preferences',{}).get('paused',True):
            raise ValueError('Pause the worker and finish the existing batch first')
        rows=c.execute(f"""SELECT j.*, {GROUP_SQL} AS previous_group FROM job j
          WHERE j.archived=0 AND j.submission_state='none' AND j.applied_at IS NULL
          AND j.status IN ('review','needs_you','matched','queued','saved','discovered')
          AND NOT EXISTS(SELECT 1 FROM event e WHERE e.job_id=j.id AND e.kind IN
            ('submitting','submitted','submission_click','submission_observation','email_receipt','reconciled'))
          AND NOT EXISTS(SELECT 1 FROM message m WHERE m.job_id=j.id)
          AND NOT EXISTS(SELECT 1 FROM job_person p WHERE p.job_id=j.id)""").fetchall()
        counts={}
        stamp=now()
        for row in rows:
            group=row['previous_group']
            if group not in ('review','needs_input','ready','unscored','scoring'):
                continue
            jid=row['id']
            c.execute("INSERT INTO retired_job VALUES(?,?,?,?,NULL)",(jid,row['external_key'],group,stamp))
            c.execute("UPDATE job SET archived=1 WHERE id=?",(jid,))
            c.execute("""UPDATE task SET state='done',updated_at=?,resolved_at=? WHERE job_id=?
                       AND state='open' AND kind IN ('review','browser','resume_review')""",(stamp,stamp,jid))
            counts[group]=counts.get(group,0)+1
        for table,scope in [('run',"kind NOT IN ('mail','answer')"),('research_run','1')]:
            c.execute(f"UPDATE {table} SET state='cancelled',updated_at=? WHERE state='queued' AND {scope}",(stamp,))
        for row in c.execute("SELECT id,external_key,url,apply_url FROM job ORDER BY archived,created_at"):
            for key in identities(dict(row)):
                c.execute('INSERT OR IGNORE INTO posting_identity VALUES(?,?)',(key,row['id']))
        profile=store.get('profile',{})
        updates=dict(targets=TARGETS,secondary=SECONDARY,exclusions=EXCLUSIONS,review_roles=ROLE_GUIDANCE,volume_mode=False)
        c.execute("INSERT INTO setting VALUES('previous_role_preferences',?)",
                  (dump({k:profile.get(k) for k in updates}),))
        c.execute("INSERT OR REPLACE INTO setting VALUES('profile',?)",(dump({**profile,**updates}),))
        c.execute("INSERT INTO setting VALUES('daily_sessions',?)",(dump({'version':VERSION,'activated':stamp,'counts':counts}),))
        return counts

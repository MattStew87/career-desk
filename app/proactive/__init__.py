"""Proactive networking. A prospect becomes a person only after preparation."""

SCHEMA = """
CREATE TABLE IF NOT EXISTS network_session(
 id TEXT PRIMARY KEY, state TEXT NOT NULL CHECK(state IN ('running','paused','finished')),
 goal INTEGER NOT NULL CHECK(goal BETWEEN 1 AND 50), created_at REAL NOT NULL,
 replenishing INTEGER NOT NULL DEFAULT 0, page INTEGER NOT NULL DEFAULT 0,
 revision INTEGER NOT NULL DEFAULT 0, reason TEXT NOT NULL DEFAULT '',
 discovered INTEGER NOT NULL DEFAULT 0, graded INTEGER NOT NULL DEFAULT 0,
 confirmed INTEGER NOT NULL DEFAULT 0, prepared INTEGER NOT NULL DEFAULT 0,
 failed INTEGER NOT NULL DEFAULT 0, interruptions INTEGER NOT NULL DEFAULT 0,
 available_at REAL NOT NULL DEFAULT 0);
CREATE UNIQUE INDEX IF NOT EXISTS network_active ON network_session((1)) WHERE state<>'finished';
CREATE INDEX IF NOT EXISTS network_recent ON network_session(created_at DESC);
CREATE TABLE IF NOT EXISTS network_pick(
 person_id TEXT PRIMARY KEY REFERENCES person(id), session_id TEXT NOT NULL REFERENCES network_session(id),
 score INTEGER NOT NULL CHECK(score BETWEEN 0 AND 100), category TEXT NOT NULL,
 affiliations TEXT NOT NULL, method TEXT NOT NULL, audience TEXT NOT NULL, why TEXT NOT NULL,
 initial TEXT NOT NULL, followup TEXT NOT NULL, subject TEXT NOT NULL, linkedin TEXT NOT NULL,
 created_at REAL NOT NULL, updated_at REAL NOT NULL, replaced_by TEXT REFERENCES person(id),
 linkedin_method TEXT NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS network_selected ON network_pick(session_id,score DESC);
CREATE INDEX IF NOT EXISTS network_rank ON network_pick(score DESC,person_id);
CREATE INDEX IF NOT EXISTS network_date ON network_pick(created_at DESC);
CREATE TABLE IF NOT EXISTS network_candidate(
 url TEXT PRIMARY KEY, identity TEXT NOT NULL UNIQUE, session_id TEXT NOT NULL REFERENCES network_session(id),
 employer TEXT NOT NULL, score INTEGER NOT NULL, audience TEXT NOT NULL, info TEXT NOT NULL,
 state TEXT NOT NULL, error TEXT NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS network_pool ON network_candidate(session_id,state,score DESC);
CREATE INDEX IF NOT EXISTS network_reserve ON network_candidate(state,score DESC);
CREATE INDEX IF NOT EXISTS person_lookup ON person(lower(name),lower(company));
CREATE INDEX IF NOT EXISTS person_url_ci ON person(lower(url));
CREATE INDEX IF NOT EXISTS network_address ON contact_email(lower(address)) WHERE state='found';
CREATE TABLE IF NOT EXISTS network_profile(url TEXT PRIMARY KEY,person_id TEXT NOT NULL REFERENCES person(id));
"""


def setup(db):
    from .conversations import SCHEMA as events, STATUS_VIEW
    db.executescript(SCHEMA + events)
    view = db.execute("SELECT sql FROM sqlite_master WHERE type='view' AND name='network_status'").fetchone()
    if not view or view[0] != STATUS_VIEW:
        db.execute('BEGIN IMMEDIATE')
        db.execute('DROP VIEW IF EXISTS network_status')
        db.execute(STATUS_VIEW)

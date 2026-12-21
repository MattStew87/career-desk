"""File-backed SQLite replay through the dashboard's authenticated ASGI paths."""

from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
import json
import sqlite3
from math import ceil
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter_ns
from typing import Callable
from unittest.mock import patch

from fastapi.testclient import TestClient

from app import api, company_policy, store as store_module, usage, worker, workflow
from app.sessions import engine
from app.store import dump
from tools.isolated import require_isolation


class FixtureClock(datetime):
    @classmethod
    def now(cls, tz=None):
        stamp = datetime(2025, 1, 15, 17, tzinfo=timezone.utc)
        return stamp.astimezone(tz) if tz else stamp.replace(tzinfo=None)


STAMP = FixtureClock.now(timezone.utc).timestamp()
DAY = 86400
JOB_COUNT = 1200
USAGE_COUNT = 10_000
REPLAY_SESSION = 'synthetic-sqlite-replay'
REVIEW_BATCH = 'batch-review'
HISTORIC_BATCH = 'batch-history'
SHORTLIST = range(1120, 1160)
STAGED = range(1160, 1200)
DESCRIPTION = ('Build and maintain end-to-end document workflows. Create integration tests, '
               'operate scheduled jobs, review operational metrics, and improve data quality.\n\n') * 16


def fixture_now():
    return STAMP


def job_id(i):
    return f'job-{i:04}'


def jobs():
    for i in range(JOB_COUNT):
        status, submission, archived = 'saved', 'none', 0
        if i < 340:
            status = 'applied' if i < 300 else 'interview' if i < 320 else 'rejected'
            submission = 'confirmed' if i % 5 else 'confirmed_manual'
        elif i < 346:
            status, submission = 'uncertain', 'pending'
        elif i < 396 or 501 <= i < 541:
            status = 'queued'
        elif i < 421:
            status = 'needs_you'
        elif i < 481:
            status = 'review'
        elif i < 501:
            status = 'matched'
        elif i in SHORTLIST:
            status, archived = ('review' if i % 3 == 0 else 'matched'), 1
        elif i in STAGED:
            status, archived = 'discovered', 1
        else:
            archived = int(i % 4 != 0)
        stamp = STAMP - i * 26381
        if i in SHORTLIST or i in STAGED:
            stamp = STAMP - (i - 1120) * 9
        url = f'https://openings.example.test/{i}'
        fit = {'role_track': ('ai', 'data')[i % 2], 'summary': 'Synthetic review evidence.'}
        if status not in ('saved', 'discovered'):
            fit.update(score=72 + i % 27, networking={'score': 55 + i % 30})
        yield (job_id(i), url, f'Example Employer {i % 243:03}',
               f'{("Workflow", "Data", "Platform", "Integration")[i % 4]} Engineer {i:04}',
               url, url, DESCRIPTION, ('Remote US', 'Boston, MA', 'Arlington, VA', '')[i % 4],
               ('greenhouse:synthetic', 'linkedin', 'indeed', 'ashby:synthetic', 'lever:synthetic')[i % 5],
               status, 90_000 + 2500 * (i % 11), 135_000 + 2500 * (i % 11), 'USD', 'year',
               dump(fit), '{}', '{}', f'Synthetic requisition note {i}', stamp, stamp, stamp,
               stamp + 120 if i < 340 else None, None, submission, archived)


def runs():
    for i in range(11_010):
        kind = ('evaluate', 'import', 'scan', 'apply', 'network_score', 'mail')[i % 6]
        jid = None if kind in ('import', 'scan', 'mail') else job_id(i % (340 if kind == 'apply' else JOB_COUNT))
        stamp = STAMP - (i + 1) * 713
        state = 'failed' if i % 17 == 0 else 'cancelled' if i % 31 == 0 else 'done'
        yield (f'run-history-{i:05}', kind, jid, '{}', state, stamp, stamp, stamp, 1, 10)
    for i in range(330):
        stamp = STAMP - DAY - i * 7
        yield (f'run-waiting-{i:03}', 'evaluate' if i % 4 else 'import', job_id(541 + i),
               '{}', 'waiting', stamp, stamp, stamp, 1, 10 + i % 7)
    for i in STAGED:
        stamp = STAMP - DAY - i
        yield (f'run-staged-{i}', 'evaluate', job_id(i), '{}', 'staged', stamp, stamp, stamp, 0, i % 19)
    for i in range(120):
        stamp = STAMP - i * 31
        kind = 'apply' if i < 30 else 'evaluate' if i < 95 else 'import'
        jid = job_id(501 + i) if kind == 'apply' else job_id(520 + i) if kind == 'evaluate' else None
        payload = dump({'url': f'https://alerts.example.test/{i}'}) if kind == 'import' else '{}'
        yield (f'run-queued-{i:03}', kind, jid, payload, 'queued', stamp, stamp, stamp, 0, i % 19)


def events():
    for i in range(9995):
        kind = ('submitting', 'submitted', 'progress', 'match', 'added', 'job_alert_import')[i % 6]
        jid = job_id(i % (340 if kind in ('submitting', 'submitted') else JOB_COUNT))
        stamp = STAMP - (i + 1) * 661
        yield (f'event-{i:05}', jid, kind, f'Synthetic {kind} evidence', '{}', stamp)
    detail = dump({'batch': REVIEW_BATCH, 'checked': 272, 'errors': 3, 'listings': 15_451})
    yield ('event-review-scan', None, 'scan', 'Synthetic source scan', detail, STAMP - 300)
    for index, i in enumerate((0, 2, 2)):
        yield (f'event-alert-{i}-{index}', job_id(340), 'job_alert_import', 'Synthetic alert',
               dump({'message_id': f'message-{i:03}'}), STAMP - 459)
    yield ('event-uncertain', job_id(340), 'submitting', 'Synthetic attempt', '{}', STAMP - DAY)


def tasks():
    for i in range(1640):
        stamp = STAMP - (i + 1) * 1619
        jid = job_id(i + 340 if i < 141 else i % JOB_COUNT)
        detail = {}
        if i < 6:
            kind = 'submission_uncertain'
        elif i < 56:
            kind = 'browser'
            detail = {'question': 'Which schedule could you work?'}
        elif i < 81:
            kind = 'browser'
        elif i < 141:
            kind = 'review'
        else:
            kind = ('followup', 'interview', 'portal', 'browser')[i % 4]
        state = 'open' if i < 220 else 'done'
        yield (f'task-{i:04}', jid, kind, f'Synthetic {kind} task', 'Synthetic task details. ' * 20,
               1 + i % 4, state, stamp + DAY if i % 3 else None, dump(detail), f'fixture-task:{i}',
               stamp, stamp, None if state == 'open' else stamp + 60)


def seed(store):
    with store.connect(True) as db:
        db.executemany('INSERT INTO setting VALUES (?, ?)', (
            ('preferences', dump({'paused': True, 'daily_limit': 30, 'company_daily_limit': 2})),
            ('daily_sessions', dump({'version': 1, 'activated': STAMP - 60 * DAY})),
        ))
        db.execute('INSERT INTO session VALUES (?,?)',
                   (sha256(REPLAY_SESSION.encode()).hexdigest(), STAMP + DAY))
        db.executemany('''INSERT INTO job(id,external_key,company,title,url,apply_url,description,location,
            source,status,salary_min,salary_max,currency,salary_period,fit,requirements,answers,notes,
            created_at,updated_at,last_seen,applied_at,posted_at,submission_state,archived)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''', jobs())
        db.executemany('''INSERT INTO run(id,kind,job_id,payload,state,available_at,created_at,updated_at,
            attempts,priority) VALUES (?,?,?,?,?,?,?,?,?,?)''', runs())
        db.executemany('INSERT INTO event VALUES (?,?,?,?,?,?)', events())
        db.executemany('INSERT INTO task VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)', tasks())
        db.executemany('INSERT INTO message VALUES (?,?,?,?,?,?,?,?,?,?)', (
            (f'message-{i:03}', f'thread-{i // 3}', 'updates@example.test', f'Synthetic message {i}',
             'Synthetic correspondence. ' * 24, STAMP - i * 21451, job_id(340 if i < 2 else i % 340),
             ('receipt', 'interview', 'rejection', 'followup', 'job_alert', 'verification')[i % 6],
             dump({'gmail_label': 'fixture'} if i % 3 else {}), 1) for i in range(400)
        ))
        db.executemany('INSERT INTO usage VALUES (?,?,?,?,?,?,?,?,?)', (
            (f'usage-{i:05}', ('codex', 'api')[i % 2], ('gpt-5.3-codex', 'gpt-5-mini', 'gpt-5.2', 'gpt-5')[i % 4],
             ('match', 'apply', 'network_score', 'research', 'answer')[i % 5], 4000 + i % 1200,
             250 + i % 70, None, job_id(i % JOB_COUNT), STAMP - (i + 1) * 239)
            for i in range(USAGE_COUNT)
        ))
        db.executemany('INSERT INTO usage_detail VALUES (?,?,?,?,?,?)', (
            (f'usage-{i:05}', 500 + i % 200, 45 + i % 30, None if i % 11 == 0 else 0.008 + i % 7 * 0.001,
             'failed' if i % 37 == 0 else 'ok', '{}') for i in range(USAGE_COUNT)
        ))
        db.executemany('INSERT INTO daily_batch VALUES (?,?,?,?,?,?,?)', (
            (REVIEW_BATCH, '2025-01-15', 'review', STAMP - 900, None, '', 1),
            (HISTORIC_BATCH, '2025-01-14', 'finished', STAMP - DAY - 900, STAMP - DAY, 'Synthetic prior search', 1),
        ))
        db.executemany('INSERT INTO batch_item VALUES (?,?,?,?,?,?)', (
            (REVIEW_BATCH, job_id(i), position, 0, 1, 'First seen') for position, i in enumerate(SHORTLIST, 1)
        ))
        db.executemany('INSERT INTO batch_item VALUES (?,?,?,?,?,?)', (
            (HISTORIC_BATCH, job_id(i), None, int(i < 481), None, None) for i in (*range(421, 481), *STAGED)
        ))
        db.executemany('INSERT INTO source(id,kind,name,locator,last_checked,last_error) VALUES (?,?,?,?,?,?)', (
            (f'source-{i:03}', ('ashby', 'greenhouse', 'lever')[i % 3], f'Synthetic board {i}',
             f'https://board.example.test/{i}', STAMP - i * 3, 'Unavailable' if i % 81 == 0 else None)
            for i in range(272)
        ))
        db.executemany('INSERT INTO networking_job(job_id,fingerprint,state,reason,updated_at) VALUES (?,?,?,?,?)', (
            (job_id(i), f'fixture:{i}', 'held' if i % 2 else 'searching', 'Synthetic research', STAMP - i)
            for i in range(481, 501)
        ))


def state_checks(body):
    groups = Counter()
    for entry in body['groups']:
        groups[entry['name']] += entry['count']
    return {'all_jobs_classified': sum(groups.values()) == JOB_COUNT,
            'queues_classified': all(groups[k] == n for k, n in {
                'applied': 320, 'unconfirmed': 6, 'needs_input': 50, 'agent_issue': 25,
                'networking_hold': 10, 'finding_contacts': 10,
            }.items()),
            'paused': body['preferences']['paused'] and body['capacity']['paused'],
            'queued_retained': body['worker']['queued'] == 120,
            'open_tasks_compact': len(body['tasks']) == 220 and all('body' not in task for task in body['tasks'])}


def today_checks(body):
    batch = body['batch']
    return {**state_checks(body),
            'shortlist_intact': batch['id'] == REVIEW_BATCH and batch['state'] == 'review'
            and batch['today'] and batch['shortlisted'] == 40 and batch['selected'] == 0
            and [item['id'] for item in batch['items']] == [job_id(i) for i in SHORTLIST],
            'source_counts': batch['sources'] == {'checked': 272, 'errors': 3} and batch['listings'] == 15_451}


def page_checks(body, total, group=None):
    items = body['items']
    return {'expected_total': body['total'] == total,
            'page_shape': len(items) == min(total, 50) and body['offset'] == 0 and body['has_more'] == (total > 50),
            'unique_rows': len({item['id'] for item in items}) == len(items),
            'summary_only': all('description' not in item for item in items),
            'correct_group': group is None or all(item['workflow_group'] == group for item in items)}


def search_checks(body):
    return {**page_checks(body, 280),
            'literal_matches': all(item['title'].startswith('Workflow Engineer ') for item in body['items']),
            'score_order': [item['fit'].get('score', -1) for item in body['items']]
            == sorted((item['fit'].get('score', -1) for item in body['items']), reverse=True)}


def detail_checks(body):
    return {'retains_uncertain_attempt': body['id'] == job_id(340) and body['submission_state'] == 'pending'
            and body['workflow_group'] == 'unconfirmed' and body['receipt_watch_until'] == STAMP - DAY + 300,
            'deduplicates_message_links': [item['id'] for item in body['messages']] == ['message-000', 'message-001', 'message-002'],
            'retains_description_and_tasks': body['description'] == DESCRIPTION
            and [task['kind'] for task in body['tasks']] == ['submission_uncertain']}


def pacing_checks(body):
    return {'remains_queued': body['id'] == job_id(510) and body['workflow_group'] == 'applying'
            and body['submission_state'] == 'none' and body['can_continue'] is False,
            'preview_counts_employer_history': body['company_pacing'] == {
                'allowed': True, 'reason': '1 of 2 employer application slots used today.', 'until': None,
            }}


def usage_checks(body):
    total = body['total']
    return {'all_calls': total['calls'] == USAGE_COUNT,
            'all_input': total['input_tokens'] == sum(4000 + i % 1200 for i in range(USAGE_COUNT)),
            'all_failure_outcomes': total['failures'] == ceil(USAGE_COUNT / 37) and total['legacy_calls'] == 0,
            'timeline_complete': len(body['timeline']) == 30 and sum(p['calls'] for p in body['timeline']) == USAGE_COUNT}


@dataclass(frozen=True)
class Workload:
    id: str
    endpoint: str
    checks: Callable[[object], dict]

    def request(self, client, store):
        if self.endpoint == 'Store.claim':
            return store.claim(('apply', 'evaluate'))
        return client.get(self.endpoint)

    def verify(self, response):
        if self.endpoint != 'Store.claim':
            if response.status_code != 200:
                return {}, {'http_success': False}
            response = response.json()
        return response, self.checks(response)


PAGE = '/api/jobs?view=summary&paged=true&limit=50'
WORKLOADS = (
    Workload('today', '/api/state?scope=today', today_checks),
    Workload('applications_state', '/api/state?scope=applications', state_checks),
    Workload('jobs_page', PAGE, lambda body: page_checks(body, 685)),
    Workload('jobs_search', PAGE + '&q=Workflow&sort=score', search_checks),
    Workload('review', PAGE + '&group=review&sort=score', lambda body: {
        **page_checks(body, 60, 'review'), 'review_versions': all('review_version' in item for item in body['items'])}),
    Workload('needs_input', PAGE + '&group=needs_input', lambda body: page_checks(body, 50, 'needs_input')),
    Workload('agent_issue', PAGE + '&group=agent_issue', lambda body: page_checks(body, 25, 'agent_issue')),
    Workload('unconfirmed', PAGE + '&group=unconfirmed', lambda body: page_checks(body, 6, 'unconfirmed')),
    Workload('applied', PAGE + '&group=applied', lambda body: page_checks(body, 320, 'applied')),
    Workload('uncertain_detail', '/api/jobs/' + job_id(340), detail_checks),
    Workload('queued_detail', '/api/jobs/' + job_id(510), pacing_checks),
    Workload('usage', '/api/usage?days=30&bucket=day', usage_checks),
    Workload('messages', '/api/messages', lambda body: {
        'visible_page_full': len(body) == 200,
        'message_categories_filtered': all(item['category'] not in ('job_alert', 'verification', 'other') for item in body)}),
    Workload('scheduler_paused_claim', 'Store.claim', lambda body: {'paused_claim_rejected': body is None}),
)


def checksum(body):
    return sha256(json.dumps(body, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def trace(workload, client, store):
    """Count one untimed operation, including connection and transaction statements."""
    counts = Counter()
    connections = 0
    connect = sqlite3.connect

    def opened(*args, **kwargs):
        nonlocal connections
        db = connect(*args, **kwargs)
        connections += 1
        db.set_trace_callback(lambda sql: counts.update([sql.lstrip().split(None, 1)[0].upper()]))
        return db

    with patch.object(sqlite3, 'connect', opened):
        workload.request(client, store)
    return connections, sum(counts.values()), dict(sorted(counts.items()))


def measure(workload, client, store, repeats):
    samples = []
    errors = 0
    first = None
    invariants = {}
    for i in range(repeats + 1):
        started = perf_counter_ns()
        response = workload.request(client, store)
        elapsed = (perf_counter_ns() - started) / 1_000_000
        body, checked = workload.verify(response)
        digest = checksum(body)
        if first is None:
            first = digest
        checked['stable_response'] = digest == first
        for key, passed in checked.items():
            invariants[key] = invariants.get(key, True) and passed
        if i:
            if all(checked.values()):
                samples.append(elapsed)
            else:
                errors += 1
    connections, statements, statement_types = trace(workload, client, store)
    return {'id': workload.id, 'endpoint': workload.endpoint, 'samples_ms': samples,
            'p50_ms': median(samples) if samples else None,
            'p95_ms': sorted(samples)[ceil(0.95 * len(samples)) - 1] if samples else None,
            'completed': len(samples), 'errors': errors,
            'throughput': 1000 * len(samples) / sum(samples) if samples else 0,
            'connections': connections, 'sql_statements': statements, 'sql_statement_types': statement_types,
            'invariants': invariants, 'checksum': first}


def run(repeats: int = 10) -> list[dict]:
    """Warm each workload once, then report latency and successful operations per second."""
    require_isolation()
    if repeats < 1:
        raise ValueError('Database replay needs at least one repeat')
    with TemporaryDirectory(prefix='career-db-replay-') as temp, \
            patch.object(usage, 'datetime', FixtureClock), patch.object(worker, 'datetime', FixtureClock), \
            patch.object(workflow, 'datetime', FixtureClock), patch.object(engine, 'datetime', FixtureClock), \
            patch.object(api, 'now', fixture_now), patch.object(store_module, 'now', fixture_now), \
            patch.object(engine, 'now', fixture_now), patch.object(company_policy, 'now', fixture_now):
        app = api.create_app(Path(temp), run_worker=False, bootstrap=False)
        store = app.state.store
        seed(store)
        with TestClient(app, cookies={'career_session': REPLAY_SESSION}, raise_server_exceptions=False) as client:
            baseline = sha256(store.path.read_bytes()).digest()
            rows = [measure(workload, client, store, repeats) for workload in WORKLOADS]
            unchanged = sha256(store.path.read_bytes()).digest() == baseline
        for row in rows:
            row['invariants']['database_unchanged'] = unchanged
        return rows

"""Known opportunities and timed source workloads. Never run a live worker."""
import json
from pathlib import Path
import random
from tempfile import TemporaryDirectory
from unittest.mock import patch

from app import discovery, job_import, matching, roles, sessions
from app.profile import Preferences, Profile
from app.sessions.engine import tick
from app.sessions.schema import activate
from app.store import Store, now
from tools.isolated import require_isolation

SPLITS = ('development', 'validation', 'heldout')


def examples(split):
    records = Path(__file__).with_name('roles.jsonl').read_text().splitlines()
    cases = [case for line in records if (case := json.loads(line))['split'] == split]
    if len(cases) != 40 or len({case['id'] for case in cases}) != 40:
        raise RuntimeError('Incomplete role examples')
    rng = random.Random(17639)
    rng.shuffle(cases)
    for case, serial in zip(cases, rng.sample(range(100000, 900000), len(cases)), strict=True):
        url = f'https://openings.example.test/{serial}'
        job = {key: case[key] for key in ('title', 'location', 'description', 'salary_max')}
        job.update(company=f'Example Works {serial}', source='fixture', external_key=url,
                   url=url, apply_url=url, salary_min=None, salary_period='year', currency='USD')
        yield case, job


def configure(path):
    store = Store(Path(path))
    store.set('profile', Profile(
        country='United States', city='Boston', region='MA', authorized_us=True,
        needs_sponsorship=False, nonremote_locations=['Boston, MA', 'Washington, DC'],
        salary_min=85000, salary_preferred_min=95000, apply_with_missing_terms=True,
    ).model_dump())
    store.set('preferences', Preferences(
        min_score=60, daily_volume_uncapped=True, provider='codex_only',
        model_codex='gpt-6.2-sol', daily_match_limit=150, daily_model_call_limit=0,
        hn_enabled=False, sec_enabled=False, telegram_enabled=False,
    ).model_dump())
    store.set('source_expansion_at', now())
    activate(store)
    return store


async def scan(split):
    require_isolation()
    with TemporaryDirectory() as folder:
        store = configure(folder)
        jobs = list(examples(split))
        store.execute("INSERT INTO source(id,kind,name,locator) VALUES('one','rss','Example','fixture')")
        sessions.action(store, 'start', {'id': None})
        run = store.claim(('scan',))

        async def download(source):
            if source['id'] != 'one':
                raise RuntimeError('Unexpected source')
            return [job.copy() for _, job in jobs]

        with patch.object(discovery, 'fetch_source', download):
            await discovery.scan(store)
        store.finish(run['id'])
        event = store.one("SELECT details FROM event WHERE kind='scan'")
        totals = json.loads(event['details'])
        if totals['errors'] or totals['listings'] != len(jobs) or totals['checked'] != 1:
            raise RuntimeError('Incomplete board scan')
        members = store.rows("""SELECT j.url FROM job j JOIN batch_item i ON j.id=i.job_id
            JOIN run r ON r.job_id=j.id AND r.kind='evaluate' AND r.state IN ('staged','queued')""")
        admitted = {row['url'] for row in members}
        if len(admitted) != len(members) or len(admitted) != totals['candidates']:
            raise RuntimeError('Intake and evaluation queue diverged')
        rows = []
        for case, job in jobs:
            reason = matching.hard_exclusion(job, store.get('profile'))
            if not reason and not roles.plausible(job):
                reason = 'Outside target duties'
            rows.append(dict(id=case['id'], expected=case['eligible'], observed=job['url'] in admitted,
                             exclusion=reason or '', title=job['title']))
        return rows, totals


# Board and alert yields are deterministic. Only the source and grader are scripted.
# The board run stays open while slow downloads and concurrent grading progress.
WORKLOADS = {
    'development': (12, 90, 7, 30, 2),
    'validation': (9, 21, 12, 10, 3),
    'heldout': (30, 150, 4, 42, 3),
}


async def schedule(split):
    require_isolation()
    initial, alerts, seconds, scan_seconds, interval = WORKLOADS[split]
    expected = min(40, initial // 3 + alerts // interval)
    wall = now()
    elapsed = 0
    with TemporaryDirectory() as folder, patch('time.time', lambda: wall + elapsed):
        store = configure(folder)
        for i in range(1, alerts + 1):
            url = f'https://www.linkedin.com/jobs/view/{8800000000+i}/'
            store.enqueue('import', payload={'url': url, 'index': i}, priority=i)
        store.enqueue('import', payload={'url': 'https://future.example.test/'}, delay=1)
        sessions.action(store, 'start', {'id': None})
        board = store.claim(('scan',))
        outcomes = {}
        for i in range(1, initial + 1):
            jid, new = store.upsert_job(dict(
                company=f'Source Lab {i}', title='Data Engineer', status='discovered',
                description='Build Python ingestion pipelines and maintain production streaming data systems.',
                location='Remote US', url=f'https://board.example.test/jobs/{i}'))
            if not new:
                raise RuntimeError('Different synthetic employers were merged')
            store.enqueue('evaluate', jid)
            outcomes[jid] = i % 3 == 0
        first_grade = None
        imports = grades = qualified = 0
        for _ in range(alerts + initial + 50):
            if board and elapsed >= scan_seconds:
                store.finish(board['id'])
                board = None
            tick(store)
            if not store.one("SELECT 1 FROM daily_batch WHERE state='searching'"):
                break
            run = store.claim(('import',))
            if run:
                payload = json.loads(run['payload'])
                i = payload['index']
                page = dict(url=payload['url'], job_data=dict(
                    title='AI Integration Engineer', company=f'Workshop {i}', location='Remote US',
                    description='Build production applications using existing language models. Maintain '
                                'Python integrations for business workflows, with retrieval and monitoring.'))
                jid = await job_import.import_posting(store, None, payload, prefetched=page)
                if not jid or jid in outcomes:
                    raise RuntimeError('Missing or duplicate synthetic alert')
                imports += 1
                outcomes[jid] = i % interval == 0
                store.finish(run['id'])
            for _ in range(3):
                grade = store.claim(('evaluate',))
                if not grade:
                    break
                if first_grade is None:
                    first_grade = elapsed
                jid = grade['job_id']
                good = outcomes[jid]
                qualified += good
                grades += 1
                store.update_job(jid, status='matched' if good else 'skipped',
                                 fit={'score': 87 if good else 30, 'role_track': 'ai'})
                store.finish(grade['id'])
            elapsed += seconds
        final = store.one('SELECT state,reason FROM daily_batch')
        picks = store.rows('SELECT job_id FROM batch_item WHERE position IS NOT NULL')
        if (store.one("SELECT 1 FROM run WHERE kind='apply'") or
                store.one('SELECT 1 FROM batch_item WHERE approved') or
                any(not outcomes[row['job_id']] for row in picks)):
            raise RuntimeError('Invalid selection or approval during scheduler replay')
        return [dict(id=split, expected=expected, observed=len(picks), final=final,
                     listings=initial+alerts, imports=imports, unread=alerts-imports, grades=grades,
                     qualified=qualified, first_grade_seconds=first_grade, elapsed_seconds=elapsed,
                     early=first_grade is not None and first_grade < scan_seconds,
                     paused=store.get('preferences')['paused'])]

"""Read-only, sanitized recurring failure report. No browser or model access."""
import argparse
from collections import Counter
import json
from pathlib import Path
import sqlite3

CATEGORIES = {
    'verification': ('captcha', 'verification', 'access denied', 'login'),
    'reader_structure': ('role-link', 'job pages', 'reader', 'adapter'),
    'missing_information': ('missing', 'required fact', 'unanswered'),
    'provider': ('quota', 'rate limit', 'provider', 'codex'),
    'transient': ('timeout', 'timed out', 'connection'),
}


def category(text):
    text = text.casefold()
    return next((name for name, words in CATEGORIES.items()
                 if any(word in text for word in words)), 'unclassified')


def report(connection):
    """Export counts only. Raw messages, employers, URLs and job IDs stay private."""
    groups = Counter()
    for kind, text in connection.execute(
            "SELECT kind,text FROM event WHERE kind IN "
            "('application_step_failed','submission_blocked','retry','provider_wait')"):
        stage = kind if kind != 'retry' else 'historical_retry'
        groups[stage, category(text or '')] += 1
    for key, raw in connection.execute(
            "SELECT key,value FROM setting WHERE key LIKE 'reader_attempt:%'"):
        try:
            value = json.loads(raw)
        except (ValueError, TypeError):
            groups['reader', 'malformed_state'] += 1
            continue
        if not isinstance(value, dict):
            groups['reader', 'malformed_state'] += 1
            continue
        if value.get('state') in ('unavailable', 'interrupted', 'exhausted'):
            groups['reader', category(value.get('error', 'reader'))] += 1
    checks = connection.execute(
        "SELECT value FROM setting WHERE key='company_board_checks'").fetchone()
    if checks:
        try:
            checks_value = json.loads(checks[0])
        except (ValueError, TypeError):
            checks_value = {}
        for value in (checks_value.values() if isinstance(checks_value, dict) else []):
            if not isinstance(value, dict):
                continue
            if value.get('state') == 'needs_adapter' or value.get('status') == 'needs_adapter':
                groups['company_board', 'reader_structure'] += 1
    return {'schema_version': 1, 'historical_counts_not_open_tasks': True,
            'limitations': ['Stage counts can overlap and must not be summed as unique employers.',
                            'Raw evidence is intentionally excluded. Repair fixtures require local review.'],
            'reproduce_reader_tests': '.venv/bin/python -m pytest tests/test_generated_readers.py',
            'groups': [
                {'stage': stage, 'category': name, 'count': count,
                 'next_test': {
                     'reader_structure': 'Reproduce with synthetic listing and detail fixtures.',
                     'verification': 'Record access blocker and verify no automatic bypass.',
                     'missing_information': 'Test missing facts remain unresolved.',
                     'provider': 'Test bounded backoff without paid fallback.',
                     'transient': 'Test bounded retry and preserved receipt state.',
                 }.get(name, 'Inspect private evidence locally before constructing a fixture.')}
                for (stage, name), count in sorted(groups.items(), key=lambda item: (-item[1], item[0]))]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('database', type=Path)
    parser.add_argument('--packets', type=Path, help='Write sanitized synthetic repair packets to a new directory')
    args = parser.parse_args()
    path = args.database.resolve()
    with sqlite3.connect(path.as_uri() + '?mode=ro', uri=True) as connection:
        connection.execute('PRAGMA query_only=ON')
        result = report(connection)
        print(json.dumps(result, indent=2))
        if args.packets:
            args.packets.mkdir(mode=0o700, parents=True, exist_ok=False)
            for group in result['groups']:
                if group['category'] == 'reader_structure':
                    packet = dict(group, fixture={
                        'board': 'https://example.org/careers',
                        'html': '<article><h3>Data Engineer</h3><a href="/jobs/one">View role</a></article><article><h3>Software Engineer</h3><a href="/jobs/two">View role</a></article>',
                        'expected_urls': ['https://example.org/jobs/one', 'https://example.org/jobs/two']},
                        reproduce='.venv/bin/python -m pytest tests/test_generated_readers.py',
                        provenance='Synthetic reproduction template. Confirm against local evidence before attributing a historical failure.')
                else:
                    packet = dict(group, reproduction_steps=[
                        'Create a temporary store with synthetic candidate and job facts.',
                        group['next_test'],
                        'Assert no application or external message was sent.'],
                        provenance='Synthetic test instructions. Historical private evidence is excluded.')
                path = args.packets / (group['stage'] + '-' + group['category'] + '.json')
                path.write_text(json.dumps(packet, indent=2) + '\n')
                path.chmod(0o600)


if __name__ == '__main__':
    main()

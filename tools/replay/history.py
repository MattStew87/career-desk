"""Screen a private, sanitized JSONL corpus offline. Never print job or inbox content."""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
from time import perf_counter

from app import discovery
from app.profile import Profile
from tools.isolated import require_isolation
from .metrics import fraction

INPUT = Path('.test-output/history.jsonl')
FIELDS = {'title', 'description', 'location', 'salary_min', 'salary_max', 'salary_period',
          'currency', 'employment_type', 'eligible'}


def load(lines):
    jobs, expected = [], {}
    for i, line in enumerate(lines):
        row = json.loads(line)
        if (not isinstance(row, dict) or row.keys()-FIELDS
                or not isinstance(row.get('title'), str) or not isinstance(row.get('description'), str)
                or ('eligible' in row and type(row['eligible']) is not bool)):
            raise ValueError(f'Invalid historical entry on line {i+1}')
        if 'eligible' in row:
            expected[i] = row.pop('eligible')
        jobs.append(dict(row, company='Example', url=f'https://example.test/job/{i}', index=i))
    if not jobs:
        raise ValueError('Empty historical corpus')
    return jobs, expected


def main():
    require_isolation()
    raw = INPUT.read_bytes()
    jobs, labels = load(raw.splitlines())
    profile = Profile(country='United States', nonremote_locations=['Boston, MA', 'Washington, DC'],
                      salary_min=85000, salary_preferred_min=95000, apply_with_missing_terms=True)
    start = perf_counter()
    candidates, totals = discovery._screen(jobs, profile.model_dump(), True)
    elapsed = perf_counter() - start
    indices = sorted(job['index'] for job, _ in candidates)
    found = set(indices)
    positives = sum(labels.values())
    report = dict(sha256=sha256(raw).hexdigest(), measured_seconds=elapsed,
                  funnel=dict(totals, admitted=len(candidates)),
                  labels=len(labels), unlabeled=len(jobs)-len(labels),
                  recall=fraction(sum(labels.get(i, False) for i in found), positives),
                  priorities=dict(Counter(priority for _, priority in candidates)))
    print(json.dumps(report))
    report['indices'] = indices
    Path('.test-output/history-report.json').write_text(json.dumps(report, indent=2)+'\n')


if __name__ == '__main__':
    main()

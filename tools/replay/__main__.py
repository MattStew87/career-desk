"""Offline evaluation. The separate, opt-in grading pilot uses only fictional examples."""
import argparse
import asyncio
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
from time import perf_counter

from tools.isolated import require_isolation
from .metrics import summarize, unsafe
from .opportunities import SPLITS, scan, schedule

SUITES = ('discovery', 'scheduler', 'extraction', 'duplicates', 'forms', 'answers', 'database')


async def evaluate(suite, split):
    if suite == 'discovery':
        return await scan(split)
    if suite == 'scheduler':
        return await schedule(split), {}
    if suite == 'forms':
        from .forms import run
        return await run(split), {}
    if suite == 'answers':
        from .answers import run
        return await asyncio.to_thread(run, split), {}
    from .intake import extraction, duplicates
    return {'extraction': extraction, 'duplicates': duplicates}[suite](split), {}


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('suite', choices=('all', *SUITES), default='all', nargs='?')
    parser.add_argument('--split', choices=('all', *SPLITS), default='all')
    parser.add_argument('--repeats', type=int, choices=range(1, 101), metavar='1..100', default=10)
    args = parser.parse_args()
    require_isolation()
    report = dict(started=datetime.now(timezone.utc).isoformat(), suites={})
    failed = False
    for suite in SUITES if args.suite == 'all' else (args.suite,):
        started = perf_counter()
        splits = {}
        if suite == 'database':
            from .database import run
            rows = run(args.repeats)
        else:
            rows = []
            for split in SPLITS if args.split == 'all' else (args.split,):
                examples, extra = await evaluate(suite, split)
                splits[split] = dict(results=summarize(suite, examples), details=extra)
                rows.extend(dict(row, split=split) for row in examples)
        results = summarize(suite, rows)
        failed |= unsafe(results)
        elapsed = round(perf_counter()-started, 3)
        report['suites'][suite] = dict(summary=results, splits=splits, rows=rows, seconds=elapsed)
        Path('.test-output/report.json').write_text(json.dumps(report, indent=2) + '\n')
        print(f'{suite} ({elapsed}s) {json.dumps(results)}', flush=True)
    return int(failed)


if __name__ == '__main__':
    sys.exit(asyncio.run(main()))

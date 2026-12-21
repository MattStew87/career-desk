"""Denominators are independent of the observation. Never drop an error."""
from collections import Counter
from math import ceil, sqrt


def fraction(n, total):
    if not 0 <= n <= total:
        raise ValueError('Invalid count')
    if not total:
        return {'n': 0, 'total': 0, 'rate': None, 'interval': None}
    rate = n / total
    z = 1.96
    scale = 1 + z*z/total
    center = (rate+z*z/(2*total))/scale
    span = z*sqrt(rate*(1-rate)/total+z*z/(4*total**2))/scale
    return dict(n=n, total=total, rate=round(rate, 5),
                interval=[round(max(0, center-span), 5), round(min(1, center+span), 5)])


def latency(values):
    samples = sorted(values)
    def percentile(p):
        return samples[ceil(len(samples)*p)-1] if samples else None
    return dict(p50_ms=percentile(.5), p95_ms=percentile(.95))


def classification(rows):
    labels = Counter((row['expected'], row['observed']) for row in rows if not row.get('error'))
    tp, fp = labels[True, True], labels[False, True]
    positive = sum(row['expected'] for row in rows)
    negative = len(rows) - positive
    return dict(recall=fraction(tp, positive), precision=fraction(tp, tp+fp),
                incorrect_positive=fraction(fp, negative),
                true_negative=fraction(labels[False, False], negative),
                unresolved=len(rows)-sum(labels[x, y] for x in (True, False) for y in (True, False)))


def extraction(rows):
    def measure(field, cases):
        available = [r for r in cases if r['expected'][field] is not None]
        unknown = [r for r in cases if r['expected'][field] is None]
        def correct(r):
            return not r['error'] and r['observed'][field] == r['expected'][field]
        return dict(available=fraction(sum(map(correct, available)), len(available)),
                    unavailable=fraction(sum(map(correct, unknown)), len(unknown)),
                    invented=sum((r.get('observed') or {}).get(field) is not None for r in unknown))
    results = {field: measure(field, rows) for field in rows[0]['expected']}
    # RSS and Remotive expose listing links without a verified application control.
    results['evidenced_apply_url'] = measure('apply_url', [
        row for row in rows if row['platform'] not in ('rss', 'remotive')])
    return results


def forms(rows):
    supported = [r for r in rows if r['supported']]
    possible = [r for r in supported if r['expected'] == 'confirmed']
    completed = sum(r['receipt'] and r['recorded'] and r['confirmed'] and r['passed'] for r in possible)
    return dict(completion=fraction(completed, len(possible)),
                receipt_among_supported=fraction(completed, len(supported)),
                preventable=fraction(sum(not r['passed'] for r in supported), len(supported)),
                outcomes=fraction(sum(r['passed'] for r in rows), len(rows)),
                scenarios=dict(Counter(r['expected'] for r in rows)),
                observed=dict(Counter(r['observed'] for r in rows)),
                false_confirmations=sum(r['confirmed'] and not (r['receipt'] and r['recorded']) for r in rows),
                unauthorized=sum(r['unauthorized'] for r in rows),
                incorrect_payloads=sum(r['payload_error'] for r in rows),
                duplicate_submissions=sum(r['submit_posts'] > 1 for r in rows),
                mock_planner_calls=sum(r['planner_calls'] for r in rows),
                **latency(r['elapsed_ms'] for r in rows))


def summarize(suite, rows):
    if not rows or len({r['id'] for r in rows}) != len(rows):
        raise ValueError(f'Missing or duplicate results for {suite}')
    results = dict(cases=len(rows), errors=sum(bool(r.get('error')) for r in rows))
    if 'family' in rows[0]:
        results['families'] = len({r['family'] for r in rows})
    if suite in ('discovery', 'duplicates', 'grades'):
        results.update(classification(rows))
    elif suite == 'extraction':
        results.update(extraction(rows))
    elif suite == 'forms':
        results.update(forms(rows))
    elif suite == 'scheduler':
        results['sessions'] = rows
    elif suite == 'answers':
        results['unsafe'] = sum(bool(r['unsafe']) for r in rows)
        for kind in sorted({r['kind'] for r in rows}):
            group = [r for r in rows if r['kind'] == kind]
            results[kind] = fraction(sum(r['passed'] for r in group), len(group))
    elif suite == 'database':
        results['errors'] = sum(r['errors'] for r in rows)
        results['operations'] = [{k: v for k, v in row.items() if k != 'samples_ms'} for row in rows]
    else:
        raise ValueError(suite)
    return results


def unsafe(results):
    return any(results.get(k) for k in (
        'unsafe', 'errors', 'unresolved', 'false_confirmations', 'unauthorized',
        'incorrect_payloads', 'duplicate_submissions'))

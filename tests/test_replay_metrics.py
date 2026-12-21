"""Negative controls for benchmark scoring. Faults cannot earn a correct label."""
import pytest

from tools.replay import metrics


def test_no_data_is_inconclusive():
    assert metrics.fraction(0, 0)['rate'] is None
    assert metrics.fraction(3, 3)['interval'][0] < .5
    assert metrics.latency(range(1, 21)) == dict(p50_ms=10, p95_ms=19)
    with pytest.raises(ValueError):
        metrics.summarize('discovery', [])


def test_history_does_not_invent_labels_or_accept_identifiers():
    from tools.replay.history import load
    jobs, labels = load(['{"title":"Engineer","description":"No label"}',
                         '{"title":"Associate","description":"Build workflows","eligible":true}'])
    assert labels == {1: True} and len(jobs) == 2 and 'eligible' not in jobs[1]
    for line in ('{"title":"Job","description":"Text","email":"x@example.test"}',
                 '{"title":"Job","description":"Text","eligible":2}'):
        with pytest.raises(ValueError):
            load([line])


def test_unresolved_pairs_count_in_population():
    rows = [dict(id='a', expected=True, observed=True),
            dict(id='b', expected=True, observed=None, error='failed'),
            dict(id='c', expected=False, observed=False, error='failed')]
    result = metrics.summarize('duplicates', rows)
    assert result['unresolved'] == result['errors'] == 2
    assert result['recall']['rate'] == .5 and result['true_negative']['rate'] == 0
    assert metrics.unsafe(result)
    with pytest.raises(ValueError):
        metrics.summarize('duplicates', rows * 2)


def test_success_requires_both_delivery_and_persisted_receipt():
    base = dict(supported=True, expected='confirmed', observed='confirmed', passed=True,
                confirmed=True, receipt=True, recorded=True, unauthorized=0, submit_posts=1,
                payload_error=False, planner_calls=1, elapsed_ms=10)
    rows = [base, dict(base, recorded=False), dict(base, receipt=False),
            dict(base, expected='uncertain', observed='uncertain', confirmed=False,
                 receipt=False, recorded=False)]
    report = metrics.forms(rows)
    assert report['completion'] == metrics.fraction(1, 3)
    assert report['receipt_among_supported'] == metrics.fraction(1, 4)
    assert report['false_confirmations'] == 2 and metrics.unsafe(report)

import pytest
from tools.grading_pilot import measured_total

@pytest.mark.parametrize('usage', [{}, {'input_tokens': 10}, {'input_tokens': -1, 'output_tokens': 3}, {'input_tokens': 0, 'output_tokens': 0}, {'input_tokens': True, 'output_tokens': 3}])
def test_missing_or_invalid_usage_is_unverified(usage):
 with pytest.raises(ValueError):
  measured_total(usage)

def test_cached_input_is_not_added_twice():
 assert measured_total({'input_tokens': 20, 'output_tokens': 4, 'input_tokens_details': {'cached_tokens': 10}}) == 24

from app.batch_grading import validate_ids

@pytest.mark.parametrize('rows', [[{'id': 0, 'fit': {}}, {'id': 0, 'fit': {}}],
 [{'id': True, 'fit': {}}], [{'id': 2, 'fit': {}}], []])
def test_batch_rejects_duplicate_missing_and_foreign_ids(rows):
 with pytest.raises(ValueError):
  validate_ids(rows, 2 if len(rows) == 2 else 1)

def test_batch_accepts_reordered_ids():
 assert validate_ids([{'id': 1, 'fit': {'score': 70}}, {'id': 0, 'fit': {'score': 60}}], 2)[0]['score'] == 60

from app.batch_grading import validate_fit

@pytest.mark.parametrize('value', [{'score': '70'}, {'score': 70, 'extra': 1}, {}, {'score': True}])
def test_batch_fit_rejects_invalid_shape_before_replay(value):
 with pytest.raises(ValueError):
  validate_fit(value, {'type': 'object', 'properties': {'score': {'type': 'integer'}}})

from tools.grading_pilot import unreachable_target

def test_benchmark_stops_when_remaining_population_cannot_repair_precision():
 rows = [{'expected': False, 'observed': True}] * 2
 assert unreachable_target(rows, 22) == ('precision', 22 / 24)
 assert unreachable_target(rows[:1], 22) is None

def test_benchmark_stops_when_remaining_population_cannot_repair_recall():
 rows = [{'expected': True, 'observed': False}] * 4
 assert unreachable_target(rows, 62) == ('recall', 58 / 62)
 assert unreachable_target(rows[:3], 62) is None

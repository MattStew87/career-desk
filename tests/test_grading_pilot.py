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

from tools.grading_pilot import token_scorecard

def call(tokens,ids):
 return {'input_tokens':tokens,'output_tokens':0,'details':{'evaluation_ids':ids,'evaluations':len(ids),'usage_complete':True}}

def test_token_denominator_excludes_population_and_local_exclusions():
 result=token_scorecard([call(15340,['one','two','three'])])
 assert result['ai_evaluated_jobs']==3
 assert result['tokens_per_ai_evaluation']==15340/3
 assert result['token_target_met'] is False

def test_failed_batch_and_retry_spend_uses_unique_postings_not_attempts():
 result=token_scorecard([call(16000,['a','b','c','d']),call(4000,['a'])])
 assert result['ai_evaluated_jobs']==4
 assert result['tokens_per_ai_evaluation']==5000
 assert result['token_target_met'] is False

def test_missing_attribution_or_usage_cannot_pass_token_target():
 assert token_scorecard([call(100,[])])['tokens_per_ai_evaluation'] is None
 data=call(100,['a']);data['details']['usage_complete']=False
 assert token_scorecard([data])['tokens_per_ai_evaluation'] is None


def test_qualification_report_keeps_unknown_review_separate_without_mutation():
 from tools.grading_evaluation import qualification_rows
 rows=[{'observed':True,'fit':{'eligibility':[{'kind':'essential','status':'unknown'}]}},
       {'observed':True,'fit':{'eligibility':[{'kind':'essential','status':'transferable'}]}},
       {'observed':True,'fit':{'eligibility':[{'kind':'employment','status':'unknown'}]}},
       {'observed':False,'fit':{}}]
 assert [row['observed'] for row in qualification_rows(rows)]==[False,True,True,False]
 assert rows[0]['observed'] is True

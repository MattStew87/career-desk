# Role selection proof

Run `.venv/bin/python -m pytest tests/test_roles.py tests/test_location_policy.py tests/test_resume_pair.py tests/test_daily_sessions.py`.
Check support automation against routine support, pipelines against reporting,
and model applications against ML training. Verify that unknown dates use
first sighting. Compare reference duties separately from salary, location
and experience eligibility. Use synthetic examples in Git.

Run `tests/test_compensation.py` to verify published annual USD base ceilings,
selective Review, score independence for graded jobs, undisclosed pay and per-job form answers.
A confirmed ceiling below the minimum can skip grading entirely.
[Compensation](../../app/compensation.py) owns the salary bands and public
response. Both screening thresholds stay out of employer-facing context.
Benefits, flexibility, growth, bonuses and equity can inform a review but
never increase a published base salary. Saved pay answers remain available
as history while a new form uses the current target and employer's range.

Run `.venv/bin/python -m pytest tests/test_routing.py` and
`node tests/review-browser.mjs` to check Review flags. Distinguish missing
evidence from a confirmed mismatch. A role with both remote and location
uncertainty gets one explanation. Expand a flag on desktop and mobile to
check the full reason. Keep the original requirement and fit score intact.

The optional worker batch grader is disabled by default. Run
`tests/test_batch_grading.py`, `tests/test_worker_batch_grading.py`,
`tests/test_batch_accounting.py`, `tests/test_grading_pilot.py` and
`tests/test_experience_preferences.py`. Check all-hit and mixed caches, malformed
responses before atomic caching, per-job callbacks, concurrent lifecycle edits,
pause while queued and in flight, claim recovery, budgets, retries and cancelled
request accounting. Missing counters must never certify the token target.
The explicit `tools.grading_evaluation` command measures temporary worker sessions
against frozen synthetic labels; it cannot activate production batching. Keep
unknown essential qualifications in Review according to the saved policy, and
report retention separately from automatic qualification.

`tests/test_tool_tenure.py` checks scoped duration evidence, dated entries,
alternatives, preferred requirements and project/professional separation.
`tests/test_answer_search.py` keeps the second employer's dates and project
boundaries with its own evidence. Office controller tests preserve residence
requirements and unexplained eligibility rejection. Provider tests keep compact
base instructions match-only, opt-in, ephemeral and read-only; changing the flag
must use a distinct match cache namespace and be recorded with usage.

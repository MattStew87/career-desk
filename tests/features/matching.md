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

The optional batch grader is disabled by default and has no live-worker wiring.
`tests/test_batch_grading.py` verifies complete response validation before cache
writes and reuses the existing qualification controller for every posting.
`tests/test_grading_pilot.py` checks complete token accounting and rejection of
duplicate, missing or foreign result IDs. The signed-in synthetic experiment is
explicitly invoked through `tools.grading_pilot`; it never starts discovery.

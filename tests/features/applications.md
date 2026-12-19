# Applications proof

Run `.venv/bin/python -m pytest tests/test_application.py tests/test_answer_search.py tests/test_daily_sessions.py tests/test_contact_mail_update.py`.
Run `node tests/daily-browser.mjs` on the isolated build. Open an agent issue,
draft a supported answer, save it and check the earlier answers and screenshot link.
Report a manual submission and verify it moves to Unconfirmed. Only an explicit
receipt or confirmation can move it to Applied. Test receipts arriving before
the report, including two roles at the same employer. Ambiguous receipts stay
unlinked. Drafts and recorded answers must never start an application.

Use `node tests/pagination-browser.mjs` for page changes, delayed filters,
contact history and saved limits. `npm run test:ui` covers retrying a failed
detail request. The daily browser fixture checks the evidence countdown
and both manual outcomes. Use `tests/test_performance.py` to guard read-only
detail access, bounded query counts and stable ordering.

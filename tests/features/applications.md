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

On an Agent Issue, use Open form and copy previously recorded answers. In
Get a draft, paste a question and select Draft answer. Check the response
against the published salary range. Use this draft should prefill Record
answer. Switch between modes, edit the actual answer and verify that no
record request fires before Save answer. Test entering a separate answer
directly, then editing its saved value. Check both widths for visible attempt
counts, a screenshot link, and a yellow confirmation panel.

Check for a receipt before submitting externally if an attempt reached Submit.
I submitted this myself reports an external submission and must never send
another one.

For Needs Answer, run `.venv/bin/python -m pytest tests/test_workflow.py tests/test_answer_search.py tests/test_responsiveness.py`
and `npm run test:ui`. Preview a free-text reply, close the drawer, then reopen
it and edit the suggested wording. Use original restores the initial text.
Only Approve and continue saves the displayed text to Saved Answers, shares
it with selected roles, and allows the usual batch checks to proceed. Verify
that an older preview cannot approve a newer rewrite. Exact choices and
simple answers such as Yes or No skip rewriting and save on one click.

# Session proof

Run `.venv/bin/python -m pytest tests/test_daily_sessions.py tests/test_parallel_applications.py`
and `node tests/daily-browser.mjs`. Verify desktop and phone captures. Pause and
resume, deselect a role and approve the rest. Two different employers can
overlap. No unchecked job runs. Next 40 excludes prior picks. Restart blocks
new reservations. Confirm that limits and referral holds persist.

For Applications → Review, run `.venv/bin/python -m pytest tests/test_review_selection.py`
and `node tests/review-browser.mjs`. Check that filtering clears selection,
that only the checked roles advance together and that another role can join
the running batch. A changed or held role must block the entire selection.

Check one-sided salary ranges in the shortlist. A pay preference change before
approval can require a new review. The Review list highlights a whole row,
including its checkbox, and omits explanations. Open a role and expand its
short requirement flags to read the original evidence.

Check the timestamp on Today. Active work shows progress counts. A finished
batch hides the count strip and the number beside the disclosure. Expand
the list to see each role’s current status. An active batch groups unfinished
roles. A finished single-role batch shows its result directly. The daily
fixture simulates that final state. Review tests exercise live approvals.

A submission attempt counts once per approved role from the start of the
latest batch. An earlier batch, duplicate attempt or a click stopped before
sending must not inflate it. Only verified receipts count as confirmed.
Open and close the roles list with Enter. Check both widths and the difference
between a form rejection and a submission stopped before sending.

For a previously approved role on hold, follow the [release check](people.md).
The hold must prevent an empty batch even if another tab still offers Resume.

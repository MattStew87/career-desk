# Session proof

Run `.venv/bin/python -m pytest tests/test_daily_sessions.py tests/test_parallel_applications.py`
and `node tests/daily-browser.mjs`. Verify desktop and phone captures. Pause and
resume, deselect a role and approve the rest. Two different employers can
overlap. No unchecked job runs. Next 40 excludes prior picks. Restart blocks
new reservations. Confirm that limits and referral holds persist.

## After the last answer

In the daily browser fixture, finish a batch with one real question. Open
that role from the recap and click Answer and continue. Verify the real
worker runs the simulated employer form once more for that role alone.
The resulting batch must finish, pause and show the updated role on reload.
No extra Resume click or new search should be necessary.

In the session tests exercise the direct and preview paths. A pending
preview, an unanswered question, a hold or missing approval cannot trigger
a submission. Check batch membership before and after a pause. Confirm
that related roles require explicit sharing and each retains its own gates.

## Review and results

For Applications → Review, run `.venv/bin/python -m pytest tests/test_review_selection.py`
and `node tests/review-browser.mjs`. Check that filtering clears selection,
that only the checked roles advance together and that another role can join
the running batch. A changed or held role must block the entire selection.

Check one-sided salary ranges in the shortlist. A pay preference change before
approval can require a new review. The Review list highlights a whole row,
including its checkbox, and omits explanations. Open a role and expand its
short requirement flags to read the original evidence.

Check the timestamp on Today and progress counts during active work.
When a batch finishes, check that the attention count includes every role
needing an answer, form review, decision, networking follow-up or resumption.
Show the first two directly. Click an action and confirm the right application
opens. Report a manual submission, verify the awaiting count and confirm a
receipt. Check that the role drops from attention and the confirmed count rises.

Open All roles with Enter. Page forward and back on desktop and phone, including
a partial last page. Return to the recap without starting a session. The daily
fixture also checks a batch with no outstanding actions, a single direct result
and an empty search. Check both widths.

A submission attempt counts once per approved role from the start of the
latest batch. An earlier batch, duplicate attempt or a click stopped before
sending must not inflate it. Only verified receipts count as confirmed.
Distinguish a form rejection from a submission stopped before sending.

For a previously approved role on hold, follow the [release check](people.md).
The hold must prevent an empty batch even if another tab still offers Resume.

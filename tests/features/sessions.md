# Session proof

Run `.venv/bin/python -m pytest tests/test_daily_sessions.py tests/test_parallel_applications.py`
and `node tests/daily-browser.mjs`. Verify desktop and phone captures. Pause and
resume, deselect a role and approve the rest. Two different employers can
overlap. Unchecked picks move to Skipped and never run. Verify Skip all requires
explicit confirmation. Next 40 excludes prior picks. Restart blocks
new reservations. Confirm that limits and referral holds persist.

## Search coverage

Run `.venv/bin/python -m tools.isolated pytest tests/test_refill.py tests/test_search_waves.py tests/test_discovery_coverage.py tests/test_efficient_grading.py tests/test_handshake.py`.
Use temporary stores and simulated providers. Verify these boundaries.

- Keep the scan running. Grading should start, a last active alert should
  leave grading free, and new alert claims should stop at 40. Check concurrent
  ticks and pause. A due alert must survive a ten-minute delay. A later alert
  must remain queued. Among staged jobs, a fresh posting should precede older
  similar jobs. With 46 available and two first-wave misses, expect 42
  grades, 40 picks and four reusable overflow roles. No application may start.
- Check checkpoint recovery after a pause, mixed publication dates, bounded
  regional pagination and both browser tracks sharing a page budget.
- Verify that a slow import cannot block the board worker. A third failure
  across old and new attempts must stop, even on reconnection.
- Repeat an unchanged grade. Changing applicant evidence or the grading route
  must invalidate the cache. Only approved roles get networking assessment.
- In `tests/daily-browser.mjs`, force two expired refreshes, check the warning
  and retry. Verify the next successful read clears it and the review shows
  the fixture listing count on desktop and mobile.

## Contact research

Use `tests/networking-browser.mjs` with a finished run and previously approved
picks. Open Research blocked from Today. Check for Try again, Apply without
networking and Skip. Skip one, retry another from the phone viewport and
reload. Check that contact research is queued and the batch is running.
Continue the third role without networking. Its status should be Ready
with a stopped test worker. Neither choice should send an extra Resume
request. Do not show Resume in Contact research.

Use `tests/test_daily_sessions.py` to check that the worker can claim the
chosen role alone. A retry must run research before applying. Check
duplicate clicks, stale decisions, explicit pauses, approval, and the
[separate hold workflow](people.md). No real employer should be contacted.

## After the last answer

In the daily browser fixture, finish a batch with one real question. Open
that role from the recap and click Answer and continue. Verify the real
worker runs the simulated employer form once more for that role alone.
When this run finishes, the full original list must remain on Today after
reload. Check that the answered role changed and that the other blockers
still prevent a search.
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
After processing stops, compare Today and Applications. Every original pick
outside Networking Hold, Unconfirmed, Applied, Rejected and Skipped must
keep Next 40 disabled. Contact research with a failed lookup must read
Research blocked. Test the server lock after midnight, a continuation, a
stale request and a released hold. Clear the last blocker and start another
search. Prior unrelated roles and overflow must stay outside the count.
Show the first two directly. Click an action and confirm the right application
opens. Report a manual submission, verify the awaiting count and confirm a
receipt. Check that the role drops from attention and the confirmed count rises.

Open All roles with Enter. Page forward and back on desktop and phone, including
a partial last page. Return to the recap without starting a session. The daily
fixture also checks a batch with no outstanding actions, a single direct result
and an empty search. Check both widths.

A submission attempt counts once per approved role from the start of the
original shortlist run, including continuations. An earlier batch, duplicate attempt or a click stopped before
sending must not inflate it. Only verified receipts count as confirmed.
Distinguish a form rejection from a submission stopped before sending.

For a previously approved role on hold, follow the [release check](people.md).
The hold must prevent an empty batch even if another tab still offers Resume.

## Generated reader repairs

Run `tests/test_generated_readers.py` and `tests/test_reader_repairs.py`. Verify
fixed-template validation, distinct complete details, semantic location evidence,
flat-file families, accessible card labels, navigation exclusion and cross-host
isolation. Test enabled-source eligibility, leases and bounded retries, pause and
session changes during validation, atomic promotion, and rollback that preserves
newer source edits. Use temporary stores; public evaluation is read-only and
must not activate or rename sources.

`tests/test_reader_evaluation.py` verifies read-only history deduplication,
stored-URL selection, complete/distinct native-feed evidence and stopping at
verification blockers. Diagnostics produce inactive private plans, never live
source changes.

# Applications proof

Run `.venv/bin/python -m pytest tests/test_application.py tests/test_answer_search.py tests/test_daily_sessions.py tests/test_contact_mail_update.py`.
Run `node tests/daily-browser.mjs` on the isolated build. Open an agent issue,
draft a supported answer, save it and check the earlier answers and screenshot link.
Report a manual submission and verify it moves to Unconfirmed. Only an explicit
receipt or confirmation can move it to Applied. Test receipts arriving before
the report, including two roles at the same employer. Ambiguous receipts stay
unlinked. Drafts and recorded answers must never start an application.

## Blocked forms

Run `.venv/bin/python -m tools.isolated replay forms` and the
`test_submission_receipts.py` and `test_answer_safety.py` suites in the
same isolation. Verify one accepted mock POST and saved receipt per success.
Check an unrelated frame, stale banner, mismatched posting, incomplete form,
changed answer revision and added consent terms. Verify holds after reopening.

Run `tests/test_application_routes.py` and `tests/test_discovery_coverage.py`.
Check that a Built In redirect to the listing itself cannot become a form.
An unresolved route stays out of a new daily pool. For an existing approved
job, verify the preflight stops before filling. Check retained pages and
changes of host. Unresponsive child frames must share one timeout and leave
the main form's validation available.
Verify an HTTP 429 response stops before any form interaction, even when
the error page contains input fields. It must leave no reusable browser page.

Run `.venv/bin/python -m pytest -q tests/test_repairs.py tests/test_application.py`.
Use local fixtures with intercepted requests. Never submit a real application.

- A verification prompt with only recognized verification or analytics traffic
  goes to Agent issue. Check the saved screenshot, reason and request log.
- Check a rejected field with analytics traffic. An invalid field alone
  cannot rule out delivery if an application request also left the browser.
- Simulate an employer POST during the final screenshot, a missing response
  and an unexpected GET from the form. Keep possible sends in Unconfirmed
  with retries blocked. An incoming email receipt takes precedence.
- Make a receipt appear on the final page check. Verify it again before
  marking Applied. If it disappears, retain the hold and saved evidence.
- Keep historical attempts intact. A missing email or an incomplete record
  cannot establish that the form failed.

## Screenshot evidence

Run `.venv/bin/python -m pytest -q tests/test_manual_screenshot.py` and
`node tests/daily-browser.mjs` against the isolated build. Use synthetic images.

- In Agent issue, choose a screenshot, cancel, then choose it again. Interrupt
  the upload and retry. Reopen the role and check the image and original link.
- Replace the image after checking the confirmation box. The box must reset.
  A stale tab cannot replace or confirm the newer version.
- Report without confirmation. Verify Unconfirmed still displays both images
  and allows replacement without changing submission status.
- Start recording an answer and choose an image. Simulate a receipt before
  reporting. Applied must retain both drafts and hide the obsolete warning
  and report button. Save both edits and reopen the role on desktop and phone.
- Run `.venv/bin/python -m pytest -q tests/test_contact_mail_update.py`.
  Direct and classified receipts should resolve only the matching application's
  blockers. Preserve follow-ups and other jobs. Low-confidence matches must
  leave the original warning open.
- Paste an image on another issue. Confirm receipt explicitly and report the
  submission. Expect Applied, a matching screenshot reference, and one new
  confirmation on Today. Verify that no employer submission was initiated.

## Application navigation

Use `node tests/pagination-browser.mjs` for page changes, delayed filters,
contact history and saved limits. At desktop and phone widths verify the
page and range align left, Next aligns right and the controls stay visible
after a failed page request. `npm run test:ui` covers retrying a failed
detail request. The daily browser fixture checks the evidence countdown
and both manual outcomes. Use `tests/test_performance.py` to guard read-only
detail access, bounded query counts and stable ordering.
Compare the stage counts with filtered results for queued, blocked and
pending jobs. Search for literal percent signs, underscores and backslashes.
Check score order across pages, including a partial last page and empty results.

On a daily-session Agent Issue, use Open form and copy previously recorded answers. In
Get a draft, paste a question and select Draft answer. Check the response
against the published salary range. Use this draft should prefill Record
answer. Switch between modes, edit the actual answer and verify that no
record request fires before Save answer. Test entering a separate answer
directly, then editing its saved value. Check both widths for visible attempt
counts, a screenshot link, and a yellow confirmation panel.

For a dropdown, paste the question again after an `Options` line, followed
by one choice per line. Preview should match the displayed casing and leave
the stored answers unchanged. Run `tests/test_daily_sessions.py -k manual_degree`
with pytest to check the posting context, missing coursework, unmatched choices,
and that saving stores the question once without the list of choices.

Check for a receipt before submitting externally if an attempt reached Submit.
I submitted this myself reports an external submission and must never send
another one.

For Needs Answer, run `.venv/bin/python -m pytest tests/test_workflow.py tests/test_answer_search.py tests/test_responsiveness.py`
and `npm run test:ui`. Preview a free-text reply, close the drawer, then reopen
it and edit the suggested wording. Use original restores the initial text.
Only Approve and continue saves the displayed text to Saved Answers, shares
it with all opted-in matching roles, and allows the usual batch checks to proceed. Verify
that an older preview cannot approve a newer rewrite. Exact choices and
simple answers such as Yes or No skip rewriting and save on one click.

## Question chat

Run `.venv/bin/python -m pytest tests/test_dashboard.py` and the overview
browser suite. Ask about the meaning of a field, then request a finished
answer in plain language and via Draft answer. Verify the employer question,
saved experience and the most recent draft are present for a revision.
Exclude the old blocker text. Keep fixed choices unchanged. A late reply
must not overwrite a newer conversation or changed question.

Inspect the phone and desktop captures. Use draft transfers only the draft,
leaving any note behind. Cancel a replacement and check the original
wording survives. Accept one and check the text remains editable. Neither
chat nor insertion should post an answer, advance a job or modify a résumé.

## Bottom actions and recovery

- In `node tests/pagination-browser.mjs`, click Next and Previous at the
  bottom on desktop and phone. The first returned row should be visible below
  the header. A cache refresh or closing details keeps your scroll position.
  Fail a page fetch. Keep the last page and total visible, then retry. Check
  that a success toast lets clicks through.
- In `npm run test:ui`, fail the bottom approval on a short phone screen.
  The error must be visible and the edited text recoverable. Retry, reopen the
  saved answer and compare the exact wording. Close while a request is pending
  and open a different job. Check for stale errors or answers.
- In `node tests/daily-browser.mjs`, open the actual test screenshot in a
  second tab. Check that attempts and the screenshot follow the manual card,
  before Form answers. Open Recorded answers with Enter, search at five
  entries, edit one, collapse and reopen. Confirm no write before Save.
  Its inner card should have a distinct outline when open and closed.
  In Needs Answer check the yellow panel and its right edge before and
  after preview, including at phone width.
- Applying hides receipt controls. In Unconfirmed, enter fewer than ten
  trimmed characters and check the countdown. Double-click Confirmed received
  with valid evidence on mobile. Expect one write and Applied. Skip must be
  absent in both states. On desktop use Confirmed failed on another role,
  verify Review, then Skip it. Confirmed failure of a manual SAIC submission
  goes straight to Skipped.

## SAIC Review

Run the backend suite with `.venv/bin/python -m pytest -q tests/test_saic.py
tests/test_saic_review.py tests/test_daily_sessions.py`. Run the overview suite
through `npm run verify:ui`. Use simulated time, Oracle responses and grades.

- Verify both DST boundaries, initial scheduling, one attempt per day, disabled
  source, paused sessions, partial feeds and interrupted grading. Check the
  previous successful scan and rows survive a failure.
- Check a prior rejected requisition, duplicated postings, legacy holds and
  cross-posts. No ordinary shortlist slot, employer reservation, research,
  email lookup or application run may result. Check 74 versus 75.
- At phone and desktop widths inspect the gold category and rows, ordering,
  posting date, pay, location, clearance, scan time and official link. Skip one
  and report another. Verify ordinary Skipped and Unconfirmed presentation,
  duplicate report rejection, receipt reconciliation and empty category removal.

## Interviews

Interviews has its own navigation item and application group. Interview-status
roles appear there, while Applied retains submitted roles, assessments and offers.
Interview stages are Needs scheduling, Scheduled and Awaiting outcome. Existing
invitations default to Needs scheduling. Stage changes are explicit user updates,
persist in requirements.interview.stage and do not infer dates, mark an application
received or send messages. The detail selector preserves all other requirements.

Run tests/test_interviews.py for group counts, filtering, persistence and receipt
state preservation. Run the interviews browser suite for desktop/mobile navigation,
a failed save followed by retry, durable stage changes and Applied visibility.


`tests/test_application_outcomes.py` covers selected-job closure/location state,
receipt and referral-history preservation, recommendation isolation, technical
blocker labels, plain-text headers, and same-tab external handoff with a rejected
employer mismatch. Browser fixtures are isolated and never submit real applications.

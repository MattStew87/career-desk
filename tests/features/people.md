# Networking proof

Run `node tests/networking-browser.mjs` and
`.venv/bin/python -m pytest tests/test_networking.py tests/test_saved_answers_referrals.py`.
Open a contact, inspect a draft and verify that changing a contact stage keeps the hold.
Release explicitly. A new score below the threshold or an essential gap
can also end a hold. Existing referral policies retain their thresholds. Verify [SAIC Review](applications.md#saic-review) separately. Never send test outreach.

Run `tests/test_networking_api.py` alongside the lookup suite. Confirm the
exact opening's manager search runs first, the configured school (Example University in the fixture) runs next and
unverified school claims get no priority. Inspect the cited work detail
and the short conversation request. An unsupported draft must not overwrite
a valid one. Confirm history, job links and independent scrolling. The notes editor is gone.
Existing notes stay in storage.

## Work email

Install the [local reader](../../tools/README.md#openenrich) first.
Run `.venv/bin/python -m pytest tests/test_openenrich.py tests/test_hunter.py tests/test_posting_boards_email.py tests/test_networking_api.py tests/test_networking.py tests/test_daily_sessions.py`.
Use synthetic responses only. Run the actual OpenEnrich reader on local
fixtures. Confirm a public hit skips both fallbacks and an employer match
shows the actual source page. Two misses allow the Free account check.
An employer 401 or 403 must stop site reads. Only a manual request after
a completed public miss may continue to that Free check. A public search
outage, timeout, rate limit or server error must skip Hunter.
Reject paid, expired, malformed or depleted allowances. Test the 51st
credit, concurrent reservations for the last credit, stale balances,
key changes, disconnects and a new billing period.

Verify that personal
and mismatched addresses are excluded, opt-outs survive rediscovery and a
concurrent public miss preserves a successful Hunter result. A provider
failure should stop further calls during cooldown. Check that a session
finishes after the contact lookup and the referral hold stays in place.

In `node tests/networking-browser.mjs`, connect the fixture key at phone
width and verify the password field clears. In People, retry a previous
lookup while paused. Simulate a restricted site and a free Finder result.
Check the inferred label, email link, absence of a fabricated source, and
unchanged paused state. Check the second contact shows a published
OpenEnrich address and source link. Disconnect and verify the setup control returns.
Never enter a real API key in a test.

## Shared statuses

Run both People browser suites and the networking API and proactive
conversation tests against disposable stores. Check the [eight statuses](../../app/proactive/README.md#progress-and-reminders)
in both dropdowns and filters. Change a shared contact in one tab, reopen
in the other and reload. Check that a reply is distinct from a meeting,
a skipped person can return to Ready and a Closed contact appears in Past.
At phone and desktop widths leave space between View profile and the
history divider. Check the Networking range on the left and Next on the right.

Verify the old status view upgrades on reopen without changing history.
A dated Contacted entry creates one reminder. A follow-up mark clears
it once across both views. Reject early or duplicate marks. Preserve job
holds and never infer a sent date for older contacts missing one.

## Directory and connections

Filter already loaded contacts by name, company, role and status. Typing
and clearing a filter within the same list must not fetch it again.
Closed uses the Past list. Switch jobs and verify
the new list is scoped to the selected job.

Check the LinkedIn and Indeed controls in Settings → Connections and Networking.
Check professional email evidence and any delivery warnings.
Verify that unavailable access remains visible on People. Use fixture accounts
only. The directory fills the available width until a contact opens.

Open a contact without a verified topic. Expect a short explanation and a blank editable note when no source supports a useful question. Invalid suggestions must leave existing text intact.
An unchanged source gets a 24-hour break from automatic retries. Personalize
rechecks immediately. A source change also permits a fresh attempt.

Give the contact a headline followed by a suggested profile. Only the
contact’s own work may support a topic. Check that the raw source still
contains the original page after drafting.

Check that a contact and employer search reads at most two article pages
per week and keeps the work source available on the contact. A verified
quote must come from the contact or their work, never the job description.
Test that an off-topic result cannot overwrite a previous draft.

The outreach guidance follows [Brown's meeting examples](https://masterscareers.brown.edu/blog/2026/04/16/networking-what-to-say-when-asking-for-an-informational-interview/)
and [Berkeley's advice on referrals](https://www.career.berkeley.edu/prepare-for-success/networking/asking-for-a-job-referral/).
Lead with a decision or detail the recipient recognizes, ask a question
they could answer from experience, and suggest a brief call. Leave referral
requests for the user after a conversation.

In a finished daily batch, open an approved job on hold. Release networking
hold should be available while Resume this application stays hidden. Release
the hold and verify Resume appears without starting a batch. The daily-session
tests also try two stale resume requests against both standard and referral
holds. Neither may create a batch. Only a separate Resume starts work.

## Proactive networking

In `tests/proactive-browser.mjs`, check Find 50 people and Find another 50
at half-screen widths with and without the sidebar. Both actions stay
centered beside the four counts while space permits. On smaller cards they
share a row below the counts. Verify the whole card fits without scrolling.


Run `.venv/bin/python -m pytest -q tests/test_proactive*.py tests/test_performance.py`.
Use a disposable store with a connected synthetic key and instrument the
Hunter transport to fail on any call. Check both the public search and
read-only profile path. Check a redirect to a paid domain, a shared surname,
conflicting affiliations, unverifiable projects and a missing method.

1. Start a people session while applications are paused. With 160 candidates
   check priority order, diversity, parallel reads, partial visibility,
   fresh sessions, replenishment, exhaustion, provider backoff and restart.
   Pausing must reject stale writes. Ending must preserve completed people.
2. Verify an edited note on a later job with the same profile. A matching
   email reply cancels the reminder. Ignore an automatic reply, an unrelated
   subject and an ambiguous sender. A manual conversation cannot release a
   job hold. Verify the same stage, notes and timeline in both tabs. Verify a reply alone leaves Conversations unchanged and a scheduled or completed call counts once. No weekly target should appear.
3. Build and run `node tests/proactive-browser.mjs` as described in the
   [feature map](README.md). Inspect desktop and mobile screenshots. Check
   tabs, progress, results, list filters, keyboard navigation, rapid profile
   switching, edit recovery, source links and next-person behavior. A copy
   or an opened composer must not mark a message sent.
4. Run the job contact browser suite alongside it. Hunter stays available
   only for eligible job contacts under the [lookup rules](#work-email). Run the
   full UI suite for navigation changes. Never start a live search for a test.

## Connection checks

Use `tests/test_networking.py` with temporary profiles and the overview browser
fixture. Verify that a transient or stale login prompt, partial page, 403, 429,
CAPTCHA or timeout cannot prompt a reconnect. Two explicit sign-in responses
must show the affected account. Verify recovery suppresses pending alerts.
Check that monitoring does not reopen a waiting import, resume a paused batch
or take control of a manual browser. Keep the controls available in Settings.

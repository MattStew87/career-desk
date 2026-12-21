# Dashboard

[DailySession.tsx](DailySession.tsx) presents the current shortlist on Today.
Board totals and candidate counts describe different stages of the search.
[Dashboard refresh](main.tsx) retries a timed-out read once and keeps the
current view. A successful read clears refresh warnings independently from
action errors. A newer request supersedes both attempts.
Only checkbox exclusions live in the browser. The server owns membership and
approval. Reopening a tab reads the current batch. A new batch resets selections.
Use [the daily browser check](../tests/daily-browser.mjs) for desktop and mobile.

[main.tsx](main.tsx) owns routes, the application drawer, task forms and Settings.
The Task component shows eligible related roles and offers opt-in sharing.
[ManualApplication.tsx](ManualApplication.tsx) handles form answers and submission
reporting. The application drawer loads linked email bodies on demand. Keep the
underlying events for receipt checks, attempt counts and duplicate prevention.
Answers combines immediate substring matches with debounced local search results.
The request body carries search text to keep it out of access log URLs.

[BrowserView.tsx](BrowserView.tsx) shows application sessions. [PeopleWorkspace.tsx](PeopleWorkspace.tsx)
and [People.tsx](People.tsx) handle networking. Settings uses [ResumePairSettings.tsx](ResumePairSettings.tsx),
[ModelRoutes.tsx](ModelRoutes.tsx) and [UsageCharts.tsx](UsageCharts.tsx).
Shared styles live in style.css and theme.css.

Interviews has separate navigation and three manual stages, Needs scheduling,
Scheduled and Awaiting outcome. The detail selector saves
`requirements.interview.stage` through `PUT /api/jobs/{id}/interview`.
Application edits preserve that metadata. Booking times and receipts remain
separate. Applied still includes assessments and offers.

Build with `npm run build`. Run `npm run test:browser` for desktop and mobile
coverage using temporary records. Never put real application records in fixtures.

While an answer is being prepared, Task opens an authenticated, cancellable
long-poll request to the answer-status route. The worker wakes all listeners
after processing. A task already completed returns immediately. The request
renews after 20 seconds, and the normal detail refresh covers interruptions.
Short answers such as Yes, No and None bypass wording cleanup entirely.
A rewrite stays on the task until explicit approval. Closing the drawer keeps
the proposed wording available. A newer preview invalidates the older token.
A suggestion in Agent issue is separate from both this approval and the
answer actually used. Open Recorded answers to search or edit those entries.

The Review list uses [review.css](review.css) and versioned selections. Run
`node tests/review-browser.mjs` for selecting multiple flags and adding to a
running batch. The application drawer cancels superseded reads and offers a
retry after a timeout. Use `node tests/pagination-browser.mjs` for rapid list
changes and `npm run test:ui` for opening a failed drawer again.

[PeopleWorkspace.tsx](PeopleWorkspace.tsx) and [people.css](people.css) keep
the selected contact and draft together. Prior notes stay in storage.
[Contact research](../app/contact_work.py) can add public work samples.
[Drafting](../app/outreach.py) distinguishes personal sources from employer
context. Suggested text stays private and requires the user to send it. Check both sizes with `node tests/networking-browser.mjs`.

## Settings and review

Today owns session controls. The former Automation bookmark opens Job preferences.
Profile keeps the submission, employer account and cover letter permissions. Saving a form preserves the other
settings. [People.tsx](People.tsx) shares sign-in controls between Connections
and Networking, and shows access problems on People. Discovery keeps leads,
watchlist history and reader tests collapsed below the board list. Long answer
previews are cropped with CSS. Edit opens the full text.

Review keeps flag details out of the list response. Opening a job reads current
checks from [matching.py](../app/matching.py). Unverified requirements and
explicit mismatches have distinct labels. Expand the explanation for evidence.
[pay.ts](pay.ts) formats the employer’s range, including one-sided ranges.
Private screening thresholds belong in Job preferences.

## Proactive networking

[Networking.tsx](Networking.tsx) opens at `#people`. The ranked list uses
50-row pages, debounced searches, and separate requests for the open profile.
While a search runs it refreshes the visible list every four seconds. A tab
with contacted people checks for replies once a minute while visible.
Open profiles use `#people/networking/<id>`. Draft edits and notes save
on a short delay and flush on navigation. Each profile's writes run in order.
Copy and Open email leave the record unchanged. Mark contacted and Mark
follow-up sent record the edited text for the selected channel.

Job contacts and Past job contacts keep their own routes and email controls.
Both tabs share stage labels and transition options in `Networking.tsx`.
A shared contact shows the same history and links back to Networking to edit
notes. The overview totals count people. Outreach results explains the overlap
between replies and calls.
Test with `node tests/proactive-browser.mjs` and `node tests/networking-browser.mjs`
against an isolated frontend build. Both suites use disposable fixture records.

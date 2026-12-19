# Dashboard

[DailySession.tsx](DailySession.tsx) presents the current shortlist on Today.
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

Build with `npm run build`. Run `npm run test:browser` for desktop and mobile
coverage using temporary records. Never put real application records in fixtures.

While an answer is being prepared, Task opens an authenticated, cancellable
long-poll request to the answer-status route. The worker wakes all listeners
after processing. A task already completed returns immediately. The request
renews after 20 seconds, and the normal detail refresh covers interruptions.
Short answers such as Yes, No and None bypass wording cleanup entirely.

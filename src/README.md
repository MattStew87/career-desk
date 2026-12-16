# Dashboard

[main.tsx](main.tsx) owns routes, the application drawer, task forms and Settings.
The Task component shows eligible related roles and offers opt-in sharing.
Answers combines immediate substring matches with debounced local search results.
The request body carries search text to keep it out of access log URLs.

[BrowserView.tsx](BrowserView.tsx) shows application sessions. [PeopleWorkspace.tsx](PeopleWorkspace.tsx)
and [People.tsx](People.tsx) handle networking. Settings uses [ResumePairSettings.tsx](ResumePairSettings.tsx),
[ModelRoutes.tsx](ModelRoutes.tsx) and [UsageCharts.tsx](UsageCharts.tsx).
Shared styles live in style.css and theme.css.

Build with `npm run build`. Run `npm run test:browser` for desktop and mobile
coverage using temporary records. Never put real application records in fixtures.

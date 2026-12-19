# Working on Career Desk

Read AGENTS.md and the [feature map](tests/features/README.md) first. Pick one
row and run its checks. Open the linked module README for detail.

- Changes to job identity, receipts or approval need the [glossary](GLOSSARY.md)
  and the [session decision](docs/adr/0001-daily-sessions.md).
- For matching or activity changes, trace the request through [the dashboard](src/README.md)
  and [backend](app/README.md) into [the scheduler](app/sessions/README.md).
- Test with temporary profiles. Keep production stores, screenshots, mail, account
  configuration and the answer bank private. Preserve the worker's pause state.

A local verification skill lives under .agents/skills/verify. The feature map
and tests are usable without that installation.

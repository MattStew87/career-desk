# Daily sessions on Pine

## Decision

SQLite owns batch state. The existing API serves the dashboard and enforces
approval. A future client can use the same local interface. Credentials, browser
state and submission reservations stay on the host.

## Reasons

The previous global resume picked up unrelated matches. A single open batch
and explicit job membership bound authorization across retries and restarts.
The shortlist freezes after grading so late arrivals cannot replace reviewed jobs.
Pine keeps watching receipts after the session ends.

## Tradeoffs

Search starts on demand. A partial source result can produce fewer than 40
strong jobs. Discovery repeats when requested. The original first-seen date
prevents repeated imports from making old listings look new. A paused session
requires an explicit resume after restart.

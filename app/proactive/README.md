# People → Networking

Choose **Find 50 people** to start one background session. Closing the browser
does not stop work. Pause and resume here independently of Today. End a
paused search to keep its results and allow another session. A short result
means the search ran out of supported matches or reached its research limit.

## Ownership

- [Session engine](sessions.py) runs under the application's existing worker
  lock. It sleeps until explicitly started or a running session is recovered.
  One SQLite index permits one unfinished session. A revision prevents a
  late page or profile from writing after pause. No job claim, approval,
  application pause, employer release or job schedule is changed.
- [Schema](__init__.py) stores a durable page cursor and a deduplicated research
  pool. A page and its cursor commit together. Preparation runs in groups
  of up to three. Each completed contact immediately becomes visible and
  sorts by the updated score. A job-specific contact found mid-search
  takes precedence. An interrupted read can repeat on restart.
- [Research and ranking](RESEARCH.md) explains source checks, evidence,
  free-only email discovery and drafting. The shortlist favors a 70/30 mix
  of relationships and opportunities among similarly ranked prospects, with
  a cap of three per employer. Empty seats never lower the acceptance floor.
- Only a verified, fully drafted introduction creates a network_pick.
  [Identity checks](identity.py) match canonical profiles, avoid duplicate
  names at the same employer and check known work addresses. A later job
  can link to the same person without copying their conversation.
  Existing job contacts remain available on their own tabs.
- [Dashboard API](api.py) pages 50 rows at a time. A selected contact loads
  its own evidence, related applications and history. A stale draft version
  cannot overwrite a newer save. Opening a profile or email composer,
  copying a draft and regenerating it never record a send.

## Progress and reminders

[Conversation events](conversations.py) store the method and actual text
when the user marks a message sent. Both People tabs use the same person,
notes and history. The latest manual event distinguishes a completed call
from a scheduled one and a skipped contact from a ready one. Legacy job
statuses and existing history stay intact.

Ready counts people currently awaiting first contact. The other totals count
distinct people across Networking sessions, including progress recorded in
Job contacts for the same person. Contacted includes everyone who reached
outreach or later. Replied includes replies, calls and referrals or opportunities.
Conversations counts people with a scheduled or completed call. One person can
reach several milestones and counts once per milestone. A follow-up adds no
new person. The API retains historical weekly send totals without a quota.

The reminder interval comes from the existing networking settings. A
contact gets one follow-up reminder. Mark a LinkedIn reply manually.
[Gmail sync](../mail.py) checks a recipient's exact work address, matching
subject and reply evidence after outreach. Ambiguous addresses and
automatic responses do not advance a conversation. Keep an eye on replies
from alternate addresses. Contact stages do not resolve job referral holds.

## Recovery and operations

Inspect network_candidate.error for unresolved research. Filtered and failed
profiles stay out of repeated searches. A temporarily inaccessible profile
can qualify on later rediscovery. A provider outage has two automatic retries
with backoff before a pause. Each search has a fixed page and preparation
budget. Replenishment draws from qualified reserves first and consumes one
skipped slot per successful replacement. It never reopens the skipped person.

Use a consistent SQLite backup before first deployment. All schema additions
are additive. With writers stopped, the previous application can run with
the additional tables left in place. Preserve newer mail, work and notes
when rolling back. Never restore a stale snapshot over current activity.

See the [verification steps](../../tests/features/people.md#proactive-networking).
Use synthetic data. Keep identities, preferences, draft text and original
source material confined to private storage.

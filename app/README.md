# Career Desk backend

Start at [api.py](api.py) for dashboard requests and [store.py](store.py) for
SQLite tables, snapshots and queue claims. [worker.py](worker.py) owns the
persistent lanes and respects pause, provider and application batch controls.

## Follow a role

1. [discovery.py](discovery.py) reads registered job sources. [posting_health.py](posting_health.py)
   checks individual roles. New employer boards are not searched or registered automatically.
2. [matching.py](matching.py) evaluates eligibility and fit. [location_policy.py](location_policy.py)
   treats the selected office cities as local areas. Neighbor names require a state
   qualifier. Check the explicit list there before expanding regional coverage.
3. [Proactive networking](proactive/README.md) runs independent, manual searches with free contact sources only.
   [networking.py](networking.py) handles contact research and referral holds.
   [research.py](research.py) looks for the opening's hiring manager, then the
   configured alumni network and relevant team members within one page budget.
   Only source-backed education influences alumni priority. [outreach.py](outreach.py)
   prepares copy-only invitations based on verified work and keeps earlier drafts
   separate. It has no delivery function.
   [Contact email](contact_email.py) checks public sources first. The
   [local OpenEnrich reader](openenrich.py) then searches the employer's
   site for an address matching the contact. It keeps the source link and
   discards ambiguous matches and guesses. Both steps work without Hunter.
   Job contacts → Find work email uses the same order for one contact while paused.

   Optional [Hunter](hunter.py) runs after both steps miss. For a manual
   lookup, an explicit employer-site refusal (401 or 403) also ends that
   step. Stop reading that site. Require a completed public search first.
   Background refusals, timeouts, rate limits and outages skip Hunter.
   Settings →
   Connections validates the Free plan and stores the key in the encrypted
   vault. Each Finder call shares a name and employer. Only matching valid
   business mailboxes are kept. Inferred addresses are labeled separately.
   A miss waits 30 days and an opt-out stops further lookups.

   Before Finder runs, the account check must confirm a current Free quota.
   A SQLite transaction reserves one credit against the smaller of Hunter's
   reported balance and the local balance, capped at 50 per billing period.
   Changing keys cannot reset the counter. Timeouts retain the reservation.
   A confirmed miss can return it if no later reservation has occurred.
   Disconnecting removes the key and preserves the counter and prior results.

   [browser.py](browser.py) checks eligibility before actions and reserves a final
   submission separately from recording a receipt.
4. [workflow.py](workflow.py) validates answers. [Answer search](answer_search/README.md)
   supplies evidence. [Ask a question](clarification.py) uses one model
   request to explain the field or write an editable first-person draft.
   Keep advice separate from draft text. The conversation lives only on
   that task. Use draft fills the editor locally. Only the regular answer
   submission and approval flow can save a fact or resume an application.
   [mail.py](mail.py) handles mailbox integration.

The private data directory contains the database, profile, documents and evidence.
Keep personal facts in the private answer bank. Use SQLite backup before bulk
changes and restore only with writers stopped. Never run a second worker on live data.

## Daily sessions

### Posting evidence

[Posting pages](posting_page.py) resolve one JobPosting from the final URL,
visible title, employer and requisition. Ambiguity falls back to visible text.
Relative links use the original document path. Only explicit, scoped controls
establish a direct route. An empty application URL leaves navigation unresolved.
The store keeps publisher identifiers, original links and field sources under
`requirements.posting` across grading and rediscovery. LinkedIn card fields
must match the posting ID, title and employer. `requirements.alert_fields`
marks fallback evidence. An alert location alone cannot authorize remote work.

[Posting identity](job_links.py) excludes shared application forms from intake
aliases. [Repost checks](reposts.py) compare employer, title, geographic scope,
requisition, distinctive details and ordered phrases. A provisional association
expires with the search. Historical messages and listing links remain evidence.
The separate submission guard still checks prior attempts and reservations.

### Application decisions

The answer bank reads answers and revisions together. The browser rechecks
citations, conflicts, consent wording and associated descriptions at action
time. Ambiguity requires review. The submission observer checks delivery from
the relevant frame and looks for a fresh, consistent receipt. A wrong opening,
an unfinished form, transport uncertainty or an unrelated page cannot clear a
pending reservation. Reconcile with authoritative evidence before any retry.
See the [replay and recovery guide](../tools/replay/README.md).

### Role coverage

[Sessions](sessions/README.md) owns the shortlist, approval and recovery rules.
[roles.py](roles.py) defines the two target catalogs. Search alternates their
keywords across batches. Employer boards cover both tracks on every search.
[matching.py](matching.py) checks the primary duties against posting evidence.
Keep matching and résumé routing covered by the role and résumé tests.

The location filter runs before discovery saves a new role, including automated
email and research imports. It also runs during grading and before application.
An explicit U.S. remote option can keep a multi-location posting eligible.
Country restrictions, known single foreign markets and mandatory relocation
can disqualify a posting. Location data alone cannot prove that a city-only
listing allows remote work. Ambiguous cases still need eligibility review.

Keep roles with missing, placeholder or broad location fields when there is no
contradictory evidence. An unknown location can stay in review. It does not
establish remote eligibility or authorize a relocation commitment.

### Indeed connection status

The research browser checks the account menu, sign-out control or a personalized
greeting with My Jobs. My Jobs alone is public. Conflicting signals are unverified.
A site restriction is distinct from an explicit sign-in prompt. The UI shows
the check time and suppresses stale results during manual sign-in, browser
errors or after 65 minutes. Test with `tests/test_networking.py`.

### Application email

[Gmail sync](mail.py) imports messages by ID. Applications → Messages reads
the job link on each message and any associated job alert. A single Gmail
thread can include several openings. [Candidate selection](knowledge.py)
uses a thread hint only when the recruiting messages agree on one job.

For supported hiring platforms, match the employer and full role from the
subject or use a unique recent submission within ten minutes. Body titles
must agree. A personalized subject needs corroboration from the body.
A matching employer domain can supplement an already confirmed submission
with an exact role and timing match. Verification codes never confirm a job.
[Verification steps](../tests/features/history.md#application-email).

### Job alerts from Handshake, LinkedIn and Wellfound

[The parser](wellfound.py) reads email content, including HTML links missing
from the text alternative. [Routing](alert_import.py) records employer names
in message history. Direct posting links enter the ordinary import pipeline. Clear alerts with usable evidence need
no model call. For unusual wording the mail classifier can identify employer
names that appear verbatim in visible text.

Handshake and Wellfound alerts can supply direct Greenhouse, Lever and Ashby
links. Handshake alerts can also contain campus or app job links. A numeric
posting ID identifies the same opportunity across campuses and tracking URLs.
LinkedIn digests supply direct job IDs. The read-only browser waits briefly
for job details and can recover an employer from a matching tab title. A
navigation page or a different listing cannot stand in for the requested role.

Career Desk leaves Wellfound pages and opaque email links alone.
If neither a usable company nor a supported posting is present, the original
message and the reason stay in mail history. No alert starts a session or
grants application approval. [Verify the route](../tests/features/history.md#job-alerts).

### Job alert import recovery

An inaccessible destination or incomplete posting ends the import with its
reason in the run history. It does not invalidate the account session. Only
recognized browser access problems on the relevant board can resume after
reconnection, with three attempts total per import. See
`tests/test_job_alert_import.py` for reconnect and failure cases.

For the alert reader upgrade, `alert_import.restage_recent(store)` previews
counts for up to 14 days of synced LinkedIn and Handshake alerts. After a
backup, `apply=True` queues eligible missed links for the next search, including
old extraction failures below the retry limit. This is an explicit repair.
Running it again does not reset attempts or restart completed imports.

### Browser access failures

Research reuses account checks for 15 minutes. Explicit connection checks still
consult the browser. A 403 or 429 pauses reads on that board in the current
browser session for 15 minutes or a longer numeric Retry-After. A successful
probe is required to show connected again. The other board can finish its
search. Discovery attempts are capped at three per scheduled search, including
reconnects. Account status distinguishes denied access, rate limits, explicit
authentication requests, verification prompts and unavailable sites. Check
`research_connection.reason` and `research_run.error` for the latest evidence.

The account monitor checks hourly in research mode and after 15 minutes for
restricted accounts. While a daily batch is paused, it only refreshes status.
It leaves manual browser windows alone. A sign-in prompt must recur on a second
account page before People or Telegram asks for a reconnect. Timeouts, stale
checks, security prompts and rate limits stay separate in Settings.

## SAIC Review

The worker starts [a separate clock](saic_review.py) under its existing process
lock. Settings → Discovery → SAIC controls the scan. On installation it
schedules the next 09:00 in America/New_York. After downtime one overdue scan can
run on startup. Each attempt advances the saved clock before network access.
A failure retains the previous successful timestamp, listings and count. Look at
the source error and the private failure event before the next morning.

[The Oracle reader](saic.py) verifies complete pagination and requisition details.
If the count changes between pages, it discards the partial list and starts over once.
Public job slugs and Oracle requisitions use different numbers. The scan checks
history across all stages, filters locally, then uses the existing grader without
a networking assessment. A required current clearance blocks eligibility.
A clearance that can be obtained later is displayed separately. Cached decisions
include a hash of the posting and profile. Only qualifying scores of 75 or more
are published, in one transaction after a final history check.

The application group is computed from the job and fit. Existing referral
records stay in history. Neither imports nor ordinary sessions may dispatch these
jobs, research contacts or reserve submissions. Skip retains the job. I applied
records a manual report, watches for mail and waits in Unconfirmed for evidence.
If receipt is explicitly disproved, the job goes to Skipped to prevent a retry.
See [verification](../tests/features/applications.md#saic-review).


### Application route and posting outcomes

Selected-job headers are read by visible role/employer identity, including
LinkedIn's plain-text headers with changing CSS classes. Published work location
and arrangement enter the import record. Before filling, explicit closure and
mandatory attendance outside saved permissions stop the unsent role; recommendation
cards and model explanations alone cannot change its status. Receipts and
referral history remain protected.

External Apply controls open in the same tab through existing employer/title
verification. Read-only LinkedIn redirect wrappers permit only HTTPS employer
destinations. Site access failures and unresolved employer links remain technical
blockers, not missing personal answers. A completed worker run means the attempt
was handled; only verified receipt evidence means the application was submitted.


RecruiterForge and Adzuna are listing intermediaries. Their page identifiers do
not establish employer requisition identities; exact employer postings must
provide the hiring organization and actual title before an identity correction.


The standard job-description and essential-duties attestation can reuse the user's
current confirmation for that exact role, with its current answer citation.
Additional conditions remain blocked and appear as an explicit review question.

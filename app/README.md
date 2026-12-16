# Career Desk backend

Start at [api.py](api.py) for dashboard requests and [store.py](store.py) for
SQLite tables, snapshots and queue claims. [worker.py](worker.py) owns the
persistent lanes and respects pause, provider and application batch controls.

## Follow a role

1. [discovery.py](discovery.py) reads job sources. [company_boards.py](company_boards.py)
   validates employer feeds. [posting_health.py](posting_health.py) checks individual roles.
2. [matching.py](matching.py) evaluates eligibility and fit. [location_policy.py](location_policy.py)
   treats the selected office cities as local areas. Neighbor names require a state
   qualifier. Check the explicit list there before expanding regional coverage.
3. [networking.py](networking.py) handles contact research and referral holds.
   [browser.py](browser.py) checks eligibility before actions and reserves a final
   submission separately from recording a receipt.
4. [workflow.py](workflow.py) validates answers. [Answer search](answer_search/README.md)
   supplies evidence. [mail.py](mail.py) handles mailbox integration.

The private data directory contains the database, profile, documents and evidence.
Keep personal facts in the private answer bank. Use SQLite backup before bulk
changes and restore only with writers stopped. Never run a second worker on live data.

## Role priorities

[roles.py](roles.py) ranks hands-on AI first, data engineering and data infrastructure
second, software engineering third and other specialties last. Concrete engineering
duties can promote a generic title. Remote work comes first within each family.
Explicit manual priorities, pipeline stages, eligibility rules and referral holds
still apply. [matching.py](matching.py) supplies the same preference order to the
grader without adding points to existing scores.

[research.py](research.py) uses a ten-slot keyword rotation with five AI, four
data and one software search. These are query slots, not quotas for applications.
Employer feeds still supply all eligible specialties.

The location filter runs before discovery saves a new role, including automated
email and research imports. It also runs during grading and before application.
An explicit U.S. remote option can keep a multi-location posting eligible.
Country restrictions, known single foreign markets and mandatory relocation
can disqualify a posting. Location data alone cannot prove that a city-only
listing allows remote work. Ambiguous cases still need eligibility review.

Keep roles with missing, placeholder or broad location fields when there is no
contradictory evidence. An unknown location can stay in review. It does not
establish remote eligibility or authorize a relocation commitment.

### One-off submissions while paused

After an explicitly authorized click, the browser watches for a delayed site
receipt for up to 15 additional seconds of polling delays. It leaves the queue
paused and never clicks again during that wait. A proven CAPTCHA-only attempt
stays in Agent Issues without a manual request. Ambiguous sends remain
unconfirmed. See the paused submission and challenge tests in tests/test_repairs.py.

### Indeed connection status

The research browser checks the account menu, sign-out control or a personalized
greeting with My Jobs. My Jobs alone is public. Conflicting signals are unverified.
A site restriction is distinct from an explicit sign-in prompt. The UI shows
the check time and suppresses stale results during manual sign-in, browser
errors or after 65 minutes. Test with `tests/test_networking.py`.

### Applied AI role selection

`roles.py` prioritizes application engineering with existing models, then data
engineering and general software. The ten-search rotation stays at 5/4/1.
Explicit ML titles and direct model-building duties are excluded at discovery,
import, grading, worker dispatch and browser preflight. Mentions of ML coworkers
or downstream users alone do not disqualify a data platform role. The grader
assesses less explicit duties. Check examples in `tests/test_roles.py`.

### Job alert import recovery

An inaccessible destination or incomplete posting ends the import with its
reason in the run history. It does not invalidate the account session. Only
recognized browser access problems on the relevant board can resume after
reconnection, with three attempts total per import. See
`tests/test_job_alert_import.py` for reconnect and failure cases.

### Browser access failures

Research reuses account checks for 15 minutes. Explicit connection checks still
consult the browser. A 403 or 429 pauses reads on that board in the current
browser session for 15 minutes or a longer numeric Retry-After. A successful
probe is required to show connected again. The other board can finish its
search. Discovery attempts are capped at three per scheduled search, including
reconnects. Account status distinguishes denied access, rate limits, explicit
authentication requests, verification prompts and unavailable sites. Check
`research_connection.reason` and `research_run.error` for the latest evidence.

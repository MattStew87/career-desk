# Daily sessions

The local dashboard reads `GET /api/state?scope=today`. POST commands at
`/api/batches/{action}` carry the last seen batch id, null before the first
search. Stale actions fail. The normal authenticated session and CSRF controls apply.

| Action | Result |
| --- | --- |
| start | Enqueue one scan plus connected browser research. Freeze up to 40 after imports and scoring settle. |
| approve | Accept a nonempty subset of the frozen ids in `jobs`. Expose those jobs to the normal pipeline. |
| pause, resume | Stop or restart the active phase. No change to daily budgets or holds. |
| finish | End a batch when workers are clear. No submissions from remaining jobs. |
| continue, approve_review | Reopen one previously approved job by `job_id`. The latter explicitly accepts flagged concerns. |

[The schema](schema.py) holds the one-open-batch constraint and the offline
migration. [Session commands](__init__.py) register stable posting identities
and check membership at claim and submission. [The scheduler](engine.py) ranks
eligible roles by fit plus a freshness bonus that declines from five points
to zero over fourteen days. Break ties by track, experience level, work
arrangement and stable id. Keep eligibility and referral thresholds on raw fit.

Unselected candidates stay hidden. A shortlisted job never competes twice.
Overflow candidates may return on a fresh sighting. A retired record keeps its
answers, evidence and document links. A fresh attempt receives the canonical
ATS key and the original first-seen date. The old key remains in retired_job.

Use `POST /api/jobs/{id}/reported` only for a manual outcome. Pending reports
stay unconfirmed. A confirmed report requires independent evidence. The
existing reconciliation endpoint handles a later receipt.

Run the [daily checks](../../tests/features/sessions.md) before rollout.

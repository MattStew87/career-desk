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
| continue | Resume a previously approved job by `job_id`. |
| approve_review | Accept flags for one `job_id` or up to 40 distinct `jobs`. The list sends `reviewed`, a map from job ID to the version shown. |

## After the last answer

Answer and continue (or Approve and continue for a rewrite) resumes a
previously approved role after its last question clears. Saving a draft
does not resume it. Each additional role selected for a shared answer
must independently qualify.

An answered role joins an applying batch or starts a continuation after
the prior batch finishes. An explicit pause stays in effect. During a
search, earlier approvals stay separate from the new shortlist. The
scheduler still checks limits, eligibility, submission history and holds.
The continuation never starts a new search or sweeps unrelated Ready roles.

## Review

Applications → Review shows eligible roles from earlier approvals. Selections
clear on a page, filter, sort or batch change. Validation and approval run
in one transaction. If a selected job changed, none of the selection starts.
Approved roles join an active application batch or start a continuation
after the last batch finishes. Paused batches require an explicit resume.
Daily budgets, referral holds and submission checks still apply.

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

Today builds the finished recap from the latest approved roles and their current
workflow stages. It previews two actions. All roles puts outstanding actions
first, four per page. Unconfirmed submissions stay in the receipt summary.
Only a confirmed submission state counts toward the confirmed total. Opening a
row goes to the existing application details without resuming the application.

Run the [daily checks](../../tests/features/sessions.md) before rollout.

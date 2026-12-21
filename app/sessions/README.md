# Daily sessions

The local dashboard reads `GET /api/state?scope=today`. POST commands at
`/api/batches/{action}` carry the last seen batch id, null before the first
search. Stale actions fail. The normal authenticated session and CSRF controls apply.

| Action | Result |
| --- | --- |
| start | Check the previous shortlist in the write transaction. Enqueue one scan plus connected browser research. Freeze up to 40 after imports and scoring settle. |
| approve | Accept a nonempty subset of the frozen ids in `jobs`. Show how many unchecked roles will move to Skipped. Only the approved jobs can run. |
| pause, resume | Stop or restart the active phase. No change to daily budgets or holds. |
| finish | End the run when workers are clear. Review requires explicit Skip all confirmation (`skip_all: true`). |
| continue | Resume a previously approved job by `job_id`. |
| approve_review | Accept flags for one `job_id` or up to 40 distinct `jobs`. The list sends `reviewed`, a map from job ID to the version shown. |

## How a search fills

1. Start opens one batch. Four board downloads share a CPU limit for HTML
   parsing and filtering. The browser searches applied AI and data roles within
   the configured page and time limits. It rotates titles between batches.
   Large custom boards keep a small recent prefix and rotate remaining detail
   links. A partial scan means some listings could not be inspected this time.
2. A separate worker reads the finite set of alerts queued and due by Start.
   Each read has 45 seconds. Later arrivals and future retries wait for the
   next search. The initial estimate is two qualifiers per five grades.
   As results arrive, divide remaining vacancies by the smoothed yield
   `(qualified + 2) / (graded + 5)` to estimate the necessary reserve.
   Pause alert reads at that many pending grades or 160, whichever is lower.
   This limits how far the alert reader gets ahead. It can refill repeatedly.
3. Local rules and posting identities screen the pool. Rank staged work by
   title, duties, level, work arrangement and recency. Once the scan starts,
   release the strongest available candidates while producers continue.
   Later arrivals compete for remaining slots. A pause retains staged work.
4. Each tick checks ownership, pause state, qualifying scores, compensation
   and pending grades in one write transaction. Release at most the vacant
   slots after subtracting queued and active grades. Stop reading alerts at
   40. Wait for running producers to settle before freezing review. The batch
   reason records a full shortlist, source exhaustion or a grading limit.
   Unused candidates can return on rediscovery. A low score never earns
   eligibility from a date bonus.
5. Matching reuses a 30-day result only when the job content, grading evidence,
   prompt, output schema and model routes still match. A daily grade defers
   the separate networking assessment until approval. Approval preserves
   referral holds and all normal submission checks.

The scan event is scoped to the batch. Listings count returned rows before
deduplication. Candidates include alerts and browser discoveries as well.
The scored count includes local screening results and cached grades. Use the
usage ledger for model calls. See [verification](../../tests/features/sessions.md#search-coverage).

## When the next 40 unlock

One search owns up to 40 ranked picks. Each pick keeps its original
`batch_item.position`. [Shortlist progress](shortlist.py) finds the most
recent search, including empty searches, and reads those picks using the
same stages as Applications. The next search unlocks once processing has
stopped and every pick is in **Networking Hold, Unconfirmed, Applied,
Rejected or Skipped**. A released hold or a failed receipt can change the
stage again before the next search. Blocked contact research needs a
decision. It does not count as a hold.

Worker runs can finish or resume one role at a time. Today uses the last
run ID for commands and the original search date, counts and roles for
progress. Retrying, ending a run and crossing midnight do not remove open
picks. Only approved jobs in the active run may execute. Unrelated past
jobs and candidates outside the shortlist stay out of the count.

## Contact research

**Try again** restarts the contact search for a blocked pick. **Apply
without networking** moves the pick to Ready. Both actions continue the
previously approved role after the worker run ends. The server checks
the contact state at the time of the decision. An explicit pause still
requires Resume on Today.

A **Networking Hold** means there is already a contact or referral.
Releasing that hold stays separate from resuming the application.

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
to zero over fourteen days. Missing or invalid dates use first sighting
with a one-point maximum. Break ties by track, experience level, work
arrangement and stable id. Keep eligibility and referral thresholds on raw fit.

Unchecked shortlist picks move to Skipped. Previously archived unchecked picks count as skipped without changing history. A shortlisted job never competes twice.
Overflow candidates may return on a fresh sighting. A retired record keeps its
answers, evidence and document links. A fresh attempt receives the canonical
ATS key and the original first-seen date. The old key remains in retired_job.

Use `POST /api/jobs/{id}/reported` only for a manual outcome. Pending reports
stay unconfirmed. A confirmed report requires independent evidence. The
existing reconciliation endpoint handles a later receipt.

Agent Issue, manually reported Unconfirmed and Applied accept a
[manual screenshot](screenshots.py) and answers for that role. A receipt
can move a role directly from Agent Issue to Applied while the user edits.
The editor stays open and the controls for reporting a submission disappear.
Uploading saves private evidence without submitting a form or changing the
stage. Each replacement adds a new file and event. The original agent capture
stays separate. The report can cite the latest saved image when the user
explicitly confirms the employer received the application. An unchecked
report stays Unconfirmed. See [verification](../../tests/features/applications.md#screenshot-evidence).

Today builds the recap from the whole requested shortlist. It previews two actions. All roles puts outstanding actions
first, four per page. Unconfirmed submissions stay in the receipt summary.
Only a confirmed submission state counts toward the confirmed total. Opening a
row goes to the existing application details without resuming the application.

Run the [daily checks](../../tests/features/sessions.md) before rollout.

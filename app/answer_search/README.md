# Answer search and reuse

[knowledge.py](../knowledge.py) builds evidence from approved résumé slots, profile
fields, ready answers and verified facts. Both approved PDFs are searched with one
context budget. Identical résumé excerpts share one slot. The retired background
field and archived documents are kept in storage. Their cited answers are skipped
when looking for current evidence. Prior form responses are scoped to the current
job and cannot alone authorize automatic resolution of a waiting question.

## Ranking

[ranking.py](ranking.py) combines token overlap, in-memory SQLite FTS5 ranking,
topic tags and cosine similarity using a local quantized MiniLM encoder. Exact
questions and explicit scope rules receive priority. Results preserve source IDs,
with space reserved for independent evidence. The focused search returns at most
14 excerpts and 6,500 characters. Rank is relevance, not confidence in an answer.
The encoder uses the first 256 tokens of each excerpt. Vector and text caches are
bounded and process-local. Restart after installing the model or to clear caches.
No private text goes to the model download host. Answer drafting still uses the
configured application provider.

## Decisions

- [rules.py](rules.py) handles narrowly phrased binary questions with explicit
  supporting facts. Ambiguous wording goes to the normal evidence path.
  Citizenship alone cannot establish permanent residence.
- [groups.py](groups.py) compares open questions within one employer, checks
  options and excludes sensitive or role-dependent wording. Sharing requires
  explicit selection. The server rechecks peers after answer cleanup.
- [workflow.py](../workflow.py) saves binary answers immediately. Longer typed
  answers use one cleanup task. Saving an answer outside a running batch cannot
  expand that batch. Submission still requires the normal worker gates.
- [location_policy.py](../location_policy.py) checks posted arrangements, explicit
  relocation requirements and declined office questions. Review ambiguous
  destinations separately. A remote option can coexist with optional relocation.

## Manual forms

[manual.py](manual.py) checks the current job and standing rules before
calling the same evidence check used for blocked questions. A draft is a
suggestion. **Save answer** records the exact wording on that role.
Editing checks the prior value. Neither action changes the global answer bank
or queues a run. Agent Issues, manually reported Unconfirmed roles and Applied
roles share this editor. A receipt arriving before the manual report still
allows recording the answers used. The same eligibility check protects
screenshot uploads against archived roles and active application runs.

For a dropdown, paste the question, a line reading `Options`, then one choice
per line. Preview and recording share the cleaned question key. Repeated labels
and selection prompts are ignored. A preview must match a supplied choice.
The posting explains which qualifications apply. Candidate claims still need
cited personal evidence. When a fact is missing the preview asks for that fact.

## Verification

Run the [answer tests](../../tests/README.md) with the encoder installed. Compare
top-three evidence against known source facts while withholding prior role answers.
Check abstention separately with conflicting evidence, different countries and
permission changes. Never use a high similarity score as submission approval.

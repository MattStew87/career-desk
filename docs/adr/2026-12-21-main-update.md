# Main update: worker batching and bounded reader repairs

## Decision

Keep batch grading disabled until both complete accuracy and measured token gates
pass. The worker integration is implemented behind `batch_grading_enabled=false`.
It groups up to four compatible first attempts, isolates job callbacks, retains
single-job retries, respects pause/session/budget controls, and refuses stale
candidate evidence or concurrent lifecycle edits. It never starts applications.

The fixed-template reader repair loop is implemented for already-enabled generated
sources. It reserves a bounded lease, validates a candidate before atomic promotion,
retains private prior/candidate evidence, and can restore the prior locator after
runtime failure. It respects pause, drain, session phase, source edits and disabled
sources. It cannot repair arbitrary code, add sources, solve CAPTCHA or guarantee
that every employer publishes extractable job details.

## Measurement

A paired development pilot had four population cases but only three AI evaluations:
one was excluded locally. Baseline used 41,276 tokens in three calls (13,758.67 per
AI evaluation); batch used 15,340 in one call (5,113.33 per AI evaluation). Both
classified four population cases correctly. The paired 62.84% token reduction did
not meet the strict less-than-5,000 target. A later four-AI-job development pilot
used 15,669 tokens (3,917.25 each), with four correct classifications. These tiny
development checks establish neither representative accuracy nor universal cost.

The independently authored 48-case synthetic check stopped after 32 cases because
its original acceptance target was unreachable. It had 16 true positives, eight
local-screen false negatives and no false positives among processed cases; the
remaining 16 cases were not evaluated. All 20 model decisions were correct against
those labels. Five provider calls used 81,458 tokens (4,072.9 per AI job), with
complete usage and no unsafe automatic matches. The fixture author subsequently
identified four generic-backend positives whose duties did not clearly meet the
configured applied-AI/data role policy. Another four positives exposed an actual
preferred-years clause bug, now fixed with focused regressions. The original
failure report is preserved. This set is no longer untouched validation; neither
correcting the parser nor questioning fixture labels converts it into a pass.

A full run of the original, unchanged 120-case corpus is recorded separately.
Its original fictional candidate evidence is unchanged; explicit absence of
clearance or a PhD from the newer fixture is not imported into that older truth.
The full run completed all 120 cases: recall 61/62 (98.39%), precision 61/65
(93.85%), no unresolved decisions and zero unsafe automatic matches. It used
393,995 tokens in 25 calls for 94 distinct AI jobs (4,191.44 tokens each), with
complete usage. It met the cost target and failed the unchanged accuracy target.
The four retained negatives had mandatory qualifications marked unknown: a
proprietary migration prerequisite, a license and two clearance requirements.
The controller kept them in review rather than claiming qualification. The missed
positive had an ML title, which the explicit ML-title policy excludes even when
duties describe applied AI. These label/policy conflicts cannot be resolved by
silently discarding unknowns, broadening ML roles or relabeling the report.
The user explicitly chose to keep uncertain roles visible for review and report
qualification separately. Without changing any model decisions, the existing
controller's supported/transferable essential-and-level criterion gives 58 true
positives, no false positives, four false negatives and 58 true negatives:
100% qualification precision, 93.55% qualification recall. The four missed
positives are the excluded ML title, unknown afternoon help-desk availability,
unknown two-year warehouse-SQL tenure and an unverified Python/SQL portfolio.
The original labels are preserved, and transferable duties are not fabricated
proof of specialized tenure. This separate metric also fails the 95% recall
requirement. Batching remains disabled.

Token reports count every input/output attempt, including failures and retries,
over distinct AI-evaluated job IDs. Cached input is already included in input;
reasoning is already included in output. Missing usage or attribution prevents a
successful token scorecard. Locally excluded and cache-only jobs do not inflate
the denominator. Classification includes local screening in end-to-end results.

## Reader evidence

New fixtures cover structured JobPosting lists, accessible labels, explicit data
URLs, malformed URL isolation, and semantic HTML location fields. The read-only
public check sampled three historical failures out of 18: zero validated. Two
boards yielded no supported role links; the third yielded product/navigation
candidates whose detail pages lacked job locations. Strict validation correctly
rejected them. Further read-only inspection found one-role boards, Notion rendering, inline
email-application roles, nonengineering vacancies, unavailable external Polymer
details, and an employer redirect. No unvalidated external-host allowance was added.

A reusable flat-file URL-family fix was validated on the canonical Dreamshift
board. Both `/careers-*.html` sample jobs published matching Dreamshift employer,
complete descriptions and remote eligibility. The program passed two distinct
detail reads, a repeated listing, cross-host isolation, and a second runtime fetch
of both jobs. The Taskdesk URL redirects to that brand; it was not silently renamed
or activated. Nested unambiguous cards now search up to three ancestors and skip
navigation/header/footer links. These changes add verified pattern support, not
universal coverage. No live source was changed or activated; other unsupported
employer cases remain explicit blockers.

## Verification and rollout

The isolated backend suite passed 1,524 tests. The final preferred-years policy
change passed 58 focused tests afterward. Final reader changes passed 30 focused
reader/repair tests afterward. All nine registered browser suites passed. The interview stage selector now appears
only in Details, with an isolated browser regression covering Messages and return
to Details. Production controls, model assignments, sources and receipts must be
preserved through deployment. No batching activation is authorized by a failed or
incomplete benchmark. Private raw reports and fixtures remain outside Git.

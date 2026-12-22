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

## Source-reconciled follow-up

The user authorized a new audit against current approved facts and saved policy.
The original corpus and results remain unchanged. A separately versioned private
corpus keeps all 120 postings, with 52 supported qualifications, 57 unsupported
qualifications and 11 unknown qualifications. Generic software tenure does not
prove specialized tool tenure. The ML-title exclusion controls the legacy-title
case; the approved portfolio supports the project case; warehouse-specific tenure
remains unknown. Retention and qualification have separate labels and metrics.
Unknowns remain visible for review and cannot be counted as qualified matches.

A baseline through approved résumé sources and selected saved answers used
502,178 tokens over 94 AI jobs (5,342.32 each). Qualification precision was 95.45%
and recall 80.77%; retention precision was 100% and recall 96.83%. This did not
pass. Source-fidelity review then restored the complete ready user-answer bank,
with original opaque source IDs and redacted contact details, rather than placing
answer text inside a synthetic résumé. All expected labels stayed frozen.

A paired four-AI-job experiment kept identical approved facts, policies, postings,
model, effort and schema. Both variants classified all four cases correctly.
The default coding-agent base used 20,555 tokens (5,138.75 each); a decision-only
base used 15,123 (3,780.75 each), a measured 26.43% reduction. The opt-in is limited
to signed-in matching with the approved model. Developer instructions, ephemeral
threads, read-only sandbox, disabled network and no-tool rules remain intact.
Match cache keys and usage metadata distinguish the variant; other purposes keep
the existing integration. This pilot alone cannot authorize production activation.

The final candidate also keeps each dated employer/project header with its own
wrapped résumé lines, checks cited specialized-duration evidence conservatively,
and corrects an office-attendance conflict only with a verified posting quote,
known city permission and the relevant profile citations. Residence and legal
restrictions, unexplained location rejection and other eligibility gates remain
protected. These changes add no candidate qualifications or experience.

## Reader inventory follow-up

Deduplication found 169 companies across 18 reader failures and 165 adapter flags,
with 14 overlapping. Two had no stored public URL. The evaluator checked all
167 available URLs, with at most two concurrent employers, one per host and a
65-second bound each. Two reader plans passed full validation and a second runtime
read; 165 URLs remained blocked. No sources were changed or activated.

The blocked results were 118 unsupported link structures, 15 boards lacking two
independent details, 10 missing locations, eight cross-host redirects, seven
incomplete details, three employer mismatches, three unavailable pages and one
browser/sign-in blocker. A targeted eight-company native-ATS fallback check added
no validated plans. These are recorded limitations, not resolved integrations.

Published remote-only metadata in semantic job headers is now extracted without
inventing a hiring country. This enabled a complete public Bubblehouse validation;
Cocient also validated in the broader inventory. The earlier canonical Dreamshift
check remains separate from the stored Taskdesk redirect and does not authorize a
rename. Parser revision three permits bounded revalidation under the existing
repair controls. General custom code repair and arbitrary portal support remain
outside the fixed-template loop.

### Final compact candidate result

The complete frozen 120-case run used 381,242 tokens in 25 calls over 94 AI jobs:
4,055.77 tokens each, with complete usage and no provider errors. Retention
precision was 100% (61/61) and recall 96.83% (61/63). Qualification precision was
97.22% (35/36) and recall 67.31% (35/52). Ten of eleven expected-unknown cases
remained reviewed; the other was classified as preferred experience from
"applicants ... are welcome" wording. The fixed label treated that requirement
as unknown. This ambiguity is preserved, not relabeled into a passing result.
The qualification recall and unknown-review acceptance gates failed. Both batching
and the compact base remain disabled in production.

Inspection found four duration-controller regressions involving mixed month/year
alternatives, a general programming range, a Python/SQL/cloud OR list, and a
comparable-backend alternative. These were corrected with focused tests after the
frozen run. A quote from the actual published location field is now accepted
narrowly for a known office permission; alert-only/HQ evidence, residence, legal
eligibility, commute-radius constraints and unexplained rejection cannot gain
that permission. The failed measured report remains immutable; these post-run
fixes are not presented as a new measured accuracy pass.

### Completed native-feed follow-up

The remaining 157 previously blocked companies were checked through the existing
read-only official-board resolver, after eight targeted samples. One additional
Ashby plan validated eight complete job records. Across the 169 distinct historical
companies, three plans are now validated and inactive; 166 remain unverified or
blocked. Public searches located official pages for the two cases lacking stored
URLs, but neither yielded a validated employer-specific two-job reader. Shared
recruiter/VC tenants were not relabeled as a single employer. The separate canonical
Dreamshift program remains outside that historical-company success count.

No live sources, application queues, receipts or pause settings were changed.


### Source-scoped controller validation and activation

The approved evidence snapshot now includes verified library facts and explicit
user answers distinguishing professional production experience from overall
coding. A named-employer duration can establish only the grounded primary Python
role scope; it cannot certify warehouse tenure, licenses, clearance or unrelated
tools. The frozen reconciled population keeps all 120 postings: 60 supported,
57 unsupported and three unknown. Labels, policy and source hashes were reviewed
before the run (corpus SHA-256 `51ebf7f59cc143606f482b0e2664fa8eb91eaed959b25d35b55e5dccdf70995f`).

The actual full run produced 100% qualification precision but 83.33% recall
(50/60), with 380,227 tokens over 94 distinct AI-evaluated jobs in 25 calls:
4,044.97 tokens per job, complete usage, no provider errors. Its failed report
is preserved. Inspection identified deterministic controller faults: retrieved
chunks omitted existing proof, a corrected office gate left a stale Skip, and
absence of an employer-specific prerequisite was mistaken for explicit conflict.
The fixes preserve genuine exclusions and restore uncertain cases to Review.

All 120 captured **post-controller fits** were then replayed against the exact
frozen requests and approved evidence through the corrected controller, including
local exclusions. Qualification precision/recall and retention precision/recall
were 100%; all three unknowns stayed in Review, with no unsafe matches. Every
result was exactly idempotent on a second pass. Original raw provider JSON was
not retained, so this is not a fresh 120-case AI accuracy run or raw-response replay.
A separate fresh balanced four-case AI smoke covered supported duration, unknown
employer prerequisites, an allowed office, and forbidden residence. It passed all
four, including both supported qualifications, with no unsafe matches/errors:
15,037 tokens in one call (3,759.25 per job). Including that repeated smoke cost
against the original 94 unique AI jobs gives 4,204.94 tokens per job. These are
small fixed benchmark results, not a universal accuracy guarantee.

Independent review accepted the combined controller replay and fresh smoke as the
activation bar. Worker batching and compact match-only base instructions are
now enabled in this private deployment; new installations still default off.
Pause, queue, source, session and submission controls are preserved. No new
applications or source activation followed this maintenance update.

The 169-company count concerns historical unsupported board/discovery records,
not 169 unparsed main-list jobs. Seventeen companies have 27 saved, described and
scored jobs; five have 14 unarchived jobs, all Skipped. None of those historical
companies has a registered source under the exact normalized employer name.
Three inactive reader plans are verified; 166 remain blocked or unverified.

Focused backend checks (105), the frontend production build and the isolated
interview browser flow passed. Interview badges now show their actual scheduling
stage, with related subtle colors; application status filters have visible
backgrounds/borders and a clear selected state. The stage selector remains on
Details only. Private evidence is under `.test-output/production-scope-v3/`.


### Employer-board discovery retired

At the user's request, automatic company-board finding and source expansion are
removed. This supersedes earlier reader-inventory/expansion plans in this ADR.
Company-lead collection, SEC funding signals, static company watchlist search,
missing-feed replacement search, expansion diagnostics and their UI are retired.
Historical company leads, attempt records, source rows, evidence and backups are
preserved; no historical data migration or deletion is required.

Registered native/generated feeds, AI job feeds, individual Hacker News job
imports and source editing remain. Repairs validate the extraction template of
an existing registered generated source; they cannot discover or register boards.
Grading batching and compact matching remain enabled, automation remains paused.


Removal validation covers retention of failed registered feeds, no automatic board
registration from saved applied-job URLs, inert historical company leads, and
company-only HN comments. Direct alert posting imports and existing generated
reader repairs remain covered. The Sources browser flow verifies registered
source controls and HN imports without retired discovery panels on desktop and
mobile. A bounded import/reference audit removed orphan imports and expansion
fixtures; maintained grading/evidence tools and historical ADRs remain.


The broad isolated regression completed with 1,534 passing and three skipped
checks. Its one failure used an already-collected obsolete performance fixture
that expected retired board-check history in the full API response. The fixture
now uses maintained saved-answer data, preserves the lightweight-state contract,
and passes all ten performance checks. Focused removal, source, reader repair,
alert import, HN, session and networking checks also pass. The frontend build and
desktop/mobile Sources browser checks pass. This was one broad run, followed by
the corrected affected test; it is not reported as an entirely green broad run
at one identical collection snapshot.

# Career Desk

A private, self-hosted job-search dashboard with a React frontend, Python/FastAPI backend, SQLite history, and bounded browser workers.

## Local setup

Use Python 3.11+ and Node.js. Create a virtual environment, install `requirements.txt`, run `npm ci`, [install the local OpenEnrich reader](tools/README.md#openenrich) with `node tools/install_openenrich.mjs` and run `npm run build`, then start `server.py --port 8765 --data-dir ./data`. The server binds to loopback. Configure your profile, approved résumés, integrations, sources and permissions in the dashboard before enabling applications.

The optional research browser is started with `tools/research_browser.py serve` and uses a dedicated private profile. Host-specific service definitions and integration executables are not distributed here.

## Workflow

- In **People → Networking**, [find up to 50 professionals](app/proactive/README.md) per manual session. Review sources and drafts, send your own messages and mark them contacted. The optional Hunter connection applies only to Job contacts.
- Choose **Start session** on Today. Review up to 40 matches and uncheck any you want to skip. Approving the shortlist moves unchecked picks to Skipped and releases only the selected jobs, subject to eligibility and referral checks. Two application workers can run in parallel across employers.
- **Next 40** unlocks after processing stops and every pick reaches Networking Hold, Unconfirmed, Applied, Rejected or Skipped. Today keeps the whole shortlist across retries and midnight. Pause stops new work and blocks new submission reservations. An application already sent may still receive a receipt.
- In Agent Issues, open **Form answers** to copy a recorded answer or paste a question for a draft. Save what you actually used to the application.
- After submitting on the employer site, choose **I submitted this myself**. Check **Unconfirmed** for the receipt or use **Record outcome** with an explicit employer response.
- **Interviews** has its own navigation item. Use **Needs scheduling**, **Scheduled** and **Awaiting outcome** to track invitations. Update the stage in the role details after booking or finishing an interview. Stages do not infer dates or confirm an application receipt. Applied retains submitted roles, assessments and offers.
- Open an application’s **Messages** tab for its linked email. People → Job contacts contains referral conversations and copy-only drafts. Settings and Sign out are at the bottom of the sidebar.
- Posting checks retain exact source URLs, skip confirmed closed roles and retry uncertain results with backoff. An unavailable generic page alone is not proof of closure.
- Company-board discovery validates linked ATS feeds, deduplicates sources and preserves disabled entries. Board discovery and contact email research respect pauses and application-only batches.
- Professional email lookup checks public sources and the employer website via OpenEnrich. Optional Hunter Free runs last. The [lookup rules](app/README.md) distinguish published addresses from verified inferences. Career Desk never sends outreach.
- CAPTCHA interactions are bounded. Unreadable widgets never count as completion; explicit verification restrictions remain marked stuck with retained evidence, without requesting manual CAPTCHA completion or repeatedly restarting.
- Private employer referral policies can put roles directly on hold without contact searches. Only an explicit release allows the normal application checks to continue. [SAIC Review](app/README.md#saic-review) runs independently at 9 AM Eastern and keeps qualifying postings out of automated applications.
- Equivalent saved answers are consolidated without deleting their historical wording. Saved answers remain searchable for future application questions.
- A submit click is not a receipt. Uncertain submissions remain held for reconciliation. Duplicate checks, employer limits, eligibility gates and networking holds remain enforced.
- Archive, Snooze and manual-add UI controls are retired. Historical records and external data APIs remain available.

## Privacy

`data/`, archives, browser profiles, credentials, local configuration and host-specific operating instructions are excluded from Git. Set personal facts through the private app rather than source defaults. Keep the entire data directory private, including its encryption key and consistent backups. Never publish live databases or screenshots containing personal records.

## Checks

Start with the [feature map](tests/features/README.md). Run backend checks through
`.venv/bin/python -m tools.isolated pytest tests` and browser checks through
`.venv/bin/python -m tools.isolated ui`. The launcher builds the frontend and
uses temporary stores, synthetic records and restricted networking. Use
`npm run build` for the production bundle. Never point tests at production data.

### Generated public-board readers

When ordinary feed validation fails on a verified employer careers page, the
company-board worker can synthesize a board-specific Python extraction function
from role-link URL families. It accepts only an exact, validated template; generated
code has no imports, shell, credentials, or independent network access. Public HTTP
and browser reads use the existing restricted reader. This supports link-based
boards with readable job details, not arbitrary site APIs or authenticated portals.

Promotion requires two distinct complete job pages, matching employers, published
locations, a repeat listing check, and cross-host isolation. Temporary failures
can retry under the same checks. Definitive unsupported results stop further
automatic attempts. Old versions and test evidence
remain in the private `data/evidence/generated-readers/` directory.

Generation has a 65-second deadline. A completed check that finds no usable board
or cannot validate job details stops immediately. Only temporary failures get up
to three attempts, at least a day apart. Attempt reservations survive interruption. Company
board discovery stops after the first definitive missing or unsupported result.
The worker retains company check history privately. Sources shows registered
boards and separate automatic reader test results.
Pauses, application-only batches, and disabled sources remain authoritative.

### Grading and improvement limits

Worker batching groups at most
four compatible evaluations, reuses cached decisions, validates the entire batch
before caching, and applies the ordinary grading gates to each job. It defaults off in new installations; the private deployment now enables it after
source-reconciled controller replay and a fresh balanced smoke passed the gates.
Provider accounting includes retries, cancellations and cached input tokens;
missing counters make the token result unverified. The optional
`grading_decision_only_enabled` setting uses compact, decision-only base
instructions only for matching on the approved signed-in model. It also defaults
off in new installations and is enabled in the private deployment after validation.
Automation remains paused; enabling these options does not start a run. See the
main-update ADR for the distinction between recorded controller replay and fresh AI results.

Enabled generated sources can repair their fixed reader template after failures.
Repairs require two complete public job pages, a repeated listing check, a second
runtime read, unchanged controls, and an atomic promotion. Private prior versions
support rollback when a promoted reader fails. Pauses, application-only sessions,
disabled sources, retry limits and a checking lease constrain this loop. This does
not write arbitrary code, activate sources or solve unsupported portal workflows.
Set `reader_repairs_enabled` to false to disable these repairs.

The failure-report command also creates sanitized templates for issues requiring
a developer. See the [current scorecard](docs/adr/2026-12-21-main-update.md) and
[earlier experiment record](docs/adr/2026-12-20-sprint.md) for measured limits.

### Dashboard reads

The UI requests page-specific state and 50-job server pages. Dashboard reads share
one read-only SQLite snapshot, and job sorting has matching indexes. Legacy full
state/job API responses remain available. Search treats `%` and `_` literally;
hidden tabs stop periodic state polling. Performance checks use temporary data:
`pytest tests/test_performance.py`, `node tests/pagination-browser.mjs`, and
`npm run test:ui`.

### Moved employer boards

Cribl and Prime Intellect use Ashby. Ramp also uses Ashby while its legacy
Greenhouse entry stays disabled. Prime Intellect posting IDs are matched against
legacy career URLs to preserve application history.

During enabled discovery, a board-level HTTP 404 or 410 on a supported employer
feed triggers one replacement search (90 seconds, at most three candidates).
A timeout, rate limit, server error or empty jobs list alone never retires a board.
A replacement needs matching employer identity, readable listings, locations,
descriptions and HTTPS job and application links. Disabled registrations are
preserved. A verified replacement uses the same registration and enters the
normal job scan on its next pass.

Without a replacement, the old registration moves to private source_repair event
history. The event includes the previous row, failure status and search evidence.
The company becomes not_found if it has no remaining registration. A distinct
employer board link in a saved job or lead can reopen the check. Repeated roles
on the same board do not. Weekly expansion skips retired addresses. A site that
silently returns a successful but stale page may still require manual review.

## Project map

- [Feature map](tests/features/README.md) pairs each workflow with its proof.
- [Daily sessions](app/sessions/README.md) covers state, ranking and approval.
- [Domain terms](GLOSSARY.md) and [the session decision](docs/adr/0001-daily-sessions.md) explain the boundaries.

- [Backend](app/README.md) covers evidence, discovery, applications and worker boundaries.
- [Answer search](app/answer_search/README.md) explains matching, answer reuse and safeguards.
- [Dashboard](src/README.md) maps the interface to the API.
- [Tests](tests/README.md) describes the local verification workflow.
- [Tools](tools/README.md) covers the local model installer and research browser.
- [Engine replay](tools/replay/README.md) covers offline evaluation, failure reproduction and release checks.

After installing the Python dependencies, run `.venv/bin/python tools/install_answer_model.py`
before starting the service to enable local semantic ranking. Without the assets,
keyword, full-text and rule matching still work.

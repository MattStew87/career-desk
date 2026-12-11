# Career Desk

A private, self-hosted job-search dashboard with a React frontend, Python/FastAPI backend, SQLite history, and bounded browser workers.

## Local setup

Use Python 3.11+ and Node.js. Create a virtual environment, install `requirements.txt`, run `npm ci` and `npm run build`, then start `server.py --port 8765 --data-dir ./data`. The server binds to loopback. Configure your profile, approved résumés, integrations, sources and permissions in the dashboard before enabling applications.

The optional research browser is started with `tools/research_browser.py serve` and uses a dedicated private profile. Host-specific service definitions and integration executables are not distributed here.

## Workflow

- Today summarizes the pipeline, blockers and daily usage. Applications contains role decisions and questions; Messages contains calls and follow-ups; People contains job-specific referral conversations and copy-only outreach drafts.
- Posting checks retain exact source URLs, skip confirmed closed roles and retry uncertain results with backoff. An unavailable generic page alone is not proof of closure.
- Company-board discovery validates linked ATS feeds, deduplicates sources and preserves disabled entries. Board discovery and contact email research respect pauses and application-only batches.
- Professional email lookup accepts public, named business-contact evidence. It does not guess addresses, verify deliverability or send outreach.
- CAPTCHA interactions are bounded. Unreadable widgets never count as completion; explicit verification restrictions remain marked stuck with retained evidence, without requesting manual CAPTCHA completion or repeatedly restarting.
- Private employer referral policies can put roles directly on hold without contact searches. Only an explicit release allows the normal application checks to continue. SAIC has a separate Networking SAIC category; the configured fit threshold must be met before a role enters that hold.
- Equivalent saved answers are consolidated without deleting their historical wording. Saved answers remain searchable for future application questions.
- A submit click is not a receipt. Uncertain submissions remain held for reconciliation. Duplicate checks, employer limits, eligibility gates and networking holds remain enforced.
- Archive, Snooze and manual-add UI controls are retired. Historical records and external data APIs remain available.

## Privacy

`data/`, archives, browser profiles, credentials, local configuration and host-specific operating instructions are excluded from Git. Set personal facts through the private app rather than source defaults. Keep the entire data directory private, including its encryption key and consistent backups. Never publish live databases or screenshots containing personal records.

## Checks

Run `.venv/bin/python -m pytest`, `npm run build`, `npm run test:browser` and `npm run test:ui`. Browser checks use temporary data directories and a separate local server with workers disabled. Never point tests at production data.

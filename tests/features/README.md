# Career Desk feature map

| User path | Implementation | Verification |
| --- | --- | --- |
| Today → Start session, pause, approve, remaining roles and Next 40 lock | [Sessions](../../app/sessions/README.md) | [Batch lifecycle](sessions.md) |
| Today → board coverage, candidate ranking, backfill and refresh recovery | [Search](../../app/sessions/README.md#how-a-search-fills) | [Search coverage](sessions.md#search-coverage) |
| Posting identity, eligibility, answer reuse and submission evidence | [Engine](../../app/README.md#posting-evidence) | [Offline replay](../../tools/replay/README.md) |
| Job preferences → ranking, salary and Review flags | [Role filters](../../app/roles.py) | [Ranking](matching.md) |
| Applications → SAIC Review, manual reporting and independent daily scan | [SAIC](../../app/README.md#saic-review) | [Schedule and workflow](applications.md#saic-review) |
| Applications → filters, pagination, selection and adding to a running batch | [Application list](../../src/main.tsx) | [Navigation](applications.md) and [Review](sessions.md) |
| Applications → Ask a question, Draft answer and Use draft | [Question chat](../../app/clarification.py) | [Drafts](applications.md#question-chat) |
| Applications → Needs answer, preview, approval and Saved answers | [Workflow](../../app/workflow.py) | [Answers](applications.md) and [automatic continuation](sessions.md#after-the-last-answer) |
| Applications → Applying, Agent issue, recorded answers, evidence and Unconfirmed | [Manual controls](../../src/ManualApplication.tsx) | [Submission and receipts](applications.md) |
| Submit → Agent issue or Unconfirmed | [Browser evidence](../../app/browser.py) and [classification](../../app/recovery.py) | [Blocked forms](applications.md#blocked-forms) |
| Agent issue → Unconfirmed or Applied, including receipts during edits | [Private screenshots](../../app/sessions/screenshots.py), [form answers](../../app/answer_search/manual.py) and [mail](../../app/mail.py) | [Screenshot evidence](applications.md#screenshot-evidence) |
| People → shared statuses, Past contacts and follow-up reminders | [Conversation history](../../app/proactive/conversations.py) | [Both contact tabs](people.md#shared-statuses) |
| People → Networking, half-screen controls, sessions, free lookup, drafts and replies | [Networking sessions](../../app/proactive/README.md) | [Proactive networking](people.md#proactive-networking) |
| Applications → Contact research, Try again and Apply without networking | [Contact decisions](../../app/networking_api.py) | [Continue a pick](sessions.md#contact-research) |
| People → Job contacts, research, conversation drafts, profile and referral holds | [Networking](../../app/networking.py) | [Contacts](people.md) |
| People → LinkedIn and Indeed connection alerts | [Account checks](../../app/research.py) | [Reconnect checks](people.md#connection-checks) |
| Connections → Hunter.io and Job contacts → work email | [Email lookup](../../app/contact_email.py), [OpenEnrich](../../app/openenrich.py) and [Hunter](../../app/hunter.py) | [Work email](people.md#work-email) |
| Handshake, LinkedIn and Wellfound alerts → session imports and employer leads | [Alert routing](../../app/alert_import.py) | [Inbox to session](history.md#job-alerts) |
| Interviews → Needs scheduling, Scheduled and Awaiting outcome | [Interview stages](../../src/README.md) | [Interview navigation and persistence](applications.md#interviews) |
| Applications → linked email | [Gmail and receipts](../../app/mail.py) | [Message matching](history.md#application-email) |
| Applications → employer portals and history | [Dashboard](../../src/README.md) | [History](history.md) |
| Settings → profile, résumés, permissions, connections, discovery, usage and backups | [Settings](../../src/main.tsx) | [Settings and evidence](history.md) |

Run `npm run verify:ui` for all registered desktop and phone browser suites and
`.venv/bin/python -m pytest -q tests` for the backend. Use temporary data only.
The runner builds once, checks fixture health and verifies that each suite
left new captures in `.test-output`. Inspect both widths for affected paths.
Each suite runs serially with its own local store and browser. The daily
fixture uses a real worker loop with synthetic employer, mail and model inputs.
External delivery and live sign-ins are outside these tests.

For a focused rerun, build from the repository root and run the named browser
file from the relevant page. For example, to repeat the daily workflow run

```sh
mkdir -p .test-output
export CAREER_FRONTEND_DIR="$(mktemp -d "$PWD/.test-output/ui-XXXXXXXX")/dist"
npm run build -- --outDir "$CAREER_FRONTEND_DIR" && node tests/daily-browser.mjs
```

After a failed fixture, retain the captures, diagnose the failure and rerun
with a fresh server. The local verify skill points here for its feature map.

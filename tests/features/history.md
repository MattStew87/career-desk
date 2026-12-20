# History proof

Run `npm run test:ui` for the full dashboard check. It includes the shorter
`npm run test:browser` suite. Check that Today shows activity and usage,
with stage filters confined to Applications. Open an application’s linked email
and check its contents. Confirm the old Messages bookmark opens Applications.
Check Settings and Sign out on mobile. Run `node tests/networking-browser.mjs`
to check referral holds, paused work and linked email.

For migrations, follow the [offline runbook](../../tools/README.md). Compare every original
job and its linked records. Repeat activation to check idempotence.

Verify all Settings tabs at desktop and phone widths. The former Automation
link should open Job preferences. Saving preferences must retain the background
limits. Check that Edit reveals a long answer beyond the preview ellipsis.
Expand the Discovery sections to check the company watchlist, early leads and
reader results. Run the source checks with `.venv/bin/python -m pytest tests/test_generated_readers.py tests/test_regional_company_sources.py tests/test_source_repairs.py`.

Check Add source and Edit answer for balanced padding, compact action buttons
and no horizontal overflow. Check that Application permissions contains three
switches, with session approval still required. A stopped reader result should
show its reason and attempt count independently of active processing.

Open Employer portals with `node tests/portals-browser.mjs`. Check a due
reminder, add and remove a synthetic portal, and check both viewport widths.
Run `node tests/resume-pair-browser.mjs` to replace one synthetic PDF while
keeping the other slot and history. Verify the legacy `#settings/review`
redirect and the saved limits in `node tests/pagination-browser.mjs`.

On Usage & backup check outcomes and model activity. The full backup download
stays disabled until acknowledged and disables again on uncheck. Test archive
contents only in `tests/test_core.py` with synthetic credentials.

Check a new profile for blank location, unset work eligibility and no assumed
salary. Saving an existing profile keeps those choices and leaves the retired
background text in private storage. It stays out of the editor and model input.
Run `.venv/bin/python -m pytest tests/test_resume_pair.py tests/test_dashboard.py`.
Verify evidence from both current PDFs reaches matching and answers, shared
passages appear once, and replacing a PDF excludes its stale citations. The
job still receives only its selected résumé.

## Application email

Run `.venv/bin/python -m pytest -q tests/test_contact_mail_update.py tests/test_connections.py tests/test_routing.py`.
Check personalized subjects, full titles including seniority, duplicate roles,
manual submission timing, and messages shared across jobs in one Gmail thread.
Replay a receipt twice and expect one event. Confirm ambiguous evidence stays
unlinked and later application stages survive. Verify a rejection or interview
request inside an acknowledgement still reaches normal classification.

Run `node tests/networking-browser.mjs` with the isolated build. The fixture
replays a synthetic Gmail history response and message through sync and matching.
Open Applied → Fixture Sound → Messages and check the receipt body in
`receipt.png`. It must be absent from the unrelated Unconfirmed role.

## Job alerts

Run `.venv/bin/python -m pytest -q tests/test_handshake.py tests/test_wellfound.py tests/test_alert_inbox.py tests/test_job_alert_import.py tests/test_connections.py`.
Use synthetic Gmail responses with separate text and HTML alternatives.
Verify repeated messages produce a single pending import and one lead.
With sessions paused, verify no job, research or application starts. Start
a synthetic batch and confirm ordinary company checks and fit grading can
pick up the lead and supported posting. Verify login, unsubscribe, directory,
tracking, disabled board and SAIC links never enter regular imports.
Check both Handshake campus URLs and LinkedIn email tracking variants. Verify
that redirected listings and page navigation alone produce no job. Replay
an old missing-details failure twice, keeping only one eligible repair and
preserving previous attempts. Reconnect must never reset the attempt limit.

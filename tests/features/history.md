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

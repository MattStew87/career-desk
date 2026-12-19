# History proof

Run `npm run test:ui` for the full dashboard check. It includes the shorter
`npm run test:browser` suite. Check that Today shows activity and usage,
with stage filters confined to Applications. Open an application’s linked email
and check its contents. Confirm the old Messages bookmark opens Applications.
Check Settings and Sign out on mobile. Run `node tests/networking-browser.mjs`
to check referral holds, paused work and linked email.

For migrations, follow the [offline runbook](../../tools/README.md). Compare every original
job and its linked records. Repeat activation to check idempotence.

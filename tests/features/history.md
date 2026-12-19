# History proof

Run `npm run test:ui` for the full dashboard check. It includes the shorter
`npm run test:browser` suite. Check that Today shows activity and usage,
with stage filters confined to Applications. Open the same email from a
reminder and from the linked application. Verify Settings and mobile navigation.

For migrations, follow the [offline runbook](../../tools/README.md). Compare every original
job and its linked records. Repeat activation to check idempotence.

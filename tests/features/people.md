# Networking proof

Run `node tests/networking-browser.mjs` and
`.venv/bin/python -m pytest tests/test_networking.py tests/test_saved_answers_referrals.py`.
Open a contact, inspect a draft and verify the hold only changes on explicit
release. The dedicated referral category requires the configured score and
does not trigger contact lookup. Never send test outreach.

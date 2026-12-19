# Networking proof

Run `node tests/networking-browser.mjs` and
`.venv/bin/python -m pytest tests/test_networking.py tests/test_saved_answers_referrals.py`.
Open a contact, inspect a draft and verify the hold only changes on explicit
release. The dedicated referral category requires the configured score and
does not trigger contact lookup. Never send test outreach.

Run `tests/test_networking_api.py` alongside the lookup suite. Confirm the
exact opening's manager search runs first, Virginia Tech runs next and
unverified school claims get no priority. Inspect the cited work detail
and the short conversation request. An unsupported draft must not overwrite
a valid one. Confirm history, job links and independent scrolling. The notes editor is gone.
Existing notes stay in storage.

Check the LinkedIn and Indeed controls in Settings → Connections and Networking.
Verify that unavailable access remains visible on People. Use fixture accounts
only. The directory fills the available width until a contact opens.

Open a contact without a verified topic. Expect an editable general introduction
and a short explanation. Invalid suggestions must leave existing text intact.
An unchanged source gets a 24-hour break from automatic retries. Personalize
rechecks immediately. A source change also permits a fresh attempt.

Give the contact a headline followed by a suggested profile. Only the
contact’s own work may support a topic. Check that the raw source still
contains the original page after drafting.

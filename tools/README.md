# Local tools

For changes to discovery, grading queues, browser behavior or receipts, use
the [isolated replay runner](replay/README.md). It creates separate loopback
and filesystem namespaces for each run. Application simulations require it.

Run `.venv/bin/python tools/install_answer_model.py` after installing requirements.
The installer downloads a pinned tokenizer and quantized ONNX model, checks both
SHA-256 digests and stores them inside the virtual environment. It skips valid
files and never reads candidate data. Restart the app to load new assets.

[research_browser.py](research_browser.py) runs the separate private research browser.
See the [viewer guide](research-browser/README.md). Answer retrieval does not
require a browser session or an authenticated model download.

## OpenEnrich

After creating `.venv` and running `npm ci`, run `node tools/install_openenrich.mjs`
from the project root. Repeat after replacing the virtual environment.
The installer uses Git and TypeScript to compile four modules from the
[pinned OpenEnrich source](https://github.com/openenrich/openenrich/tree/570042c8b5db008aeb9026e4c2cfbd7f90712b82)
into `.venv/openenrich` with the upstream license. No upstream install
scripts run. Review changes to these modules before updating the pin.

At runtime [the reader](openenrich.mjs) receives a name, domain and public
page contents over a local pipe. Python handles network requests, including
robots.txt, the homepage and up to three linked pages. Paid providers,
SMTP probes and pattern-only guesses are excluded. Run the
[work email tests](../tests/features/people.md#work-email) before deployment.

## Offline daily session migration

Pause the old worker and check both job and research queues for in-flight work.
Stop the dedicated service. Run `.venv/bin/python -m tools.daily_migration DIRECTORY`
first on an isolated SQLite backup, then on the intended private directory.
The command takes the worker lock, saves an SQLite snapshot and reports the
affected groups. Review counts and integrity checks before restarting.
It preserves the original role fields in the previous_role_preferences setting.

For immediate rollback keep writers stopped. Snapshot the current database
with SQLite's backup API, restore the reported pre-change snapshot with the
same API and restore the matching code and frontend. Verify integrity, row
counts and pause state. If new receipts or user edits have arrived, reconcile
them on a copy before switching. Never overwrite newer history with an old file.

## Sprint diagnostics and grading experiments

Run `.venv/bin/python -m tools.failure_report data/career.sqlite3` for a sanitized
read-only historical summary. Add `--packets .test-output/new-repair-packets` to
write synthetic repair templates into a new private directory.

Run `.venv/bin/python -m tools.grading_pilot --jobs 4` for a signed-in-only
synthetic pilot through the disabled-by-default batch helper. Use `--benchmark`
only after a valid pilot succeeds to measure the complete 120-example corpus.
Runtime settings, live queues and sources are unchanged. See
`docs/adr/2026-12-20-sprint.md` for evidence limits and release requirements.

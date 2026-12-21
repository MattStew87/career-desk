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

The older `tools.grading_pilot` remains available for development. For worker-path
measurement, run:

```sh
.venv/bin/python -m tools.grading_evaluation --corpus tools/replay/roles.jsonl --candidate-evidence /private/synthetic-evidence.txt --output .test-output/new-grading-run --complete
```

This uses temporary daily-session workers and the approved signed-in provider.
`--single` measures the ordinary grader. Frozen expected labels are excluded from
model payloads. Reports count local screening in accuracy and count unique AI
jobs, all attempts and all known input/output tokens in the cost denominator.
Incomplete usage cannot pass. Each output directory must be new; fixtures and
reports remain private. This consumes signed-in quota, changes no live settings,
and never activates batching.

Run `.venv/bin/python -m tools.reader_evaluation data/career.sqlite3 --output
.test-output/new-reader-run --limit 3` for three public checks from failed
reader history. Explicit limits from 1 to 250 allow bounded larger checks. The database is opened read-only, no sources are changed, and
private artifacts retain exact blockers. Passing fixture tests alone does not
establish that an employer website is supported.

See `docs/adr/2026-12-21-main-update.md` for the current scorecard.

For a source-reconciled benchmark, add `--profile /private/policy.json` and
`--source-snapshot /private/approved-sources.json`. The private snapshot preserves
approved document and user-answer IDs while redacting contact details. Cases can
declare `expected_qualification` as `supported`, `unsupported` or `unknown`; all
remain in the population. Unknown qualifications must stay in review and cannot
count as certified qualified. Retention is reported separately. `--decision-only`
opts the temporary store into compact base instructions for the approved match
model; it never changes live settings.

For a deduplicated reader inventory, add `--include-company-checks --limit 169
--concurrency 2`. The evaluator uses previously checked public URLs, reads no
credentials, limits each employer to 65 seconds and serializes shared hosts.
`--company NAME` selects stored companies; `--resolve-official-feeds` can validate
existing native ATS adapters discovered through official pages. Verification
blockers stop alternative access attempts. Plans remain private and inactive.


`python -m tools.grading_replay --recorded /private/report.json --corpus
/private/roles.jsonl --profile /private/policy.json --source-snapshot
/private/sources.json --input-functions /private/frozen-functions.json --output
/private/replay` reconstructs all frozen requests and replays captured
post-controller fits without model calls. It checks source/policy/corpus and
input-preparation hashes, repeats postprocessing for idempotence, and preserves
the original token accounting. It cannot recover missing raw provider responses
or establish fresh model accuracy. New grading runs retain opaque per-call case
IDs and raw decisions in private reports, never in published documentation.

# Local tools

Run `.venv/bin/python tools/install_answer_model.py` after installing requirements.
The installer downloads a pinned tokenizer and quantized ONNX model, checks both
SHA-256 digests and stores them inside the virtual environment. It skips valid
files and never reads candidate data. Restart the app to load new assets.

[research_browser.py](research_browser.py) runs the separate private research browser.
See the [viewer guide](research-browser/README.md). Answer retrieval does not
require a browser session or an authenticated model download.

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

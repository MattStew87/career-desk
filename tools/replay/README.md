# Offline engine evaluation

Use a Linux checkout with the project virtual environment, frontend dependencies,
Bubblewrap, user namespaces and Playwright Chromium. Run from the repository root.

```sh
.venv/bin/python -m tools.isolated check
.venv/bin/python -m tools.isolated pytest tests/test_offline.py
.venv/bin/python -m tools.isolated replay all
.venv/bin/python -m tools.isolated pytest tests
.venv/bin/python -m tools.isolated ui
```

Require both negative checks before application experiments. If isolation fails,
fix the runtime before continuing. The launcher mounts an allowlist of code and
dependencies read-only, hides the host home, data and Git directory, clears the
environment, creates a new network namespace and verifies loopback isolation.
Each run has private temporary storage and its own writable evidence directory.
The mock form server and browser restrict destinations and requests independently.
Never run the inner transport directly, attach real profiles or use employer
submissions as a check. The UI command builds and exercises all registered browser suites.

## Interpret the results

The launcher prints the private evidence directory under `.test-output`.
Open its `report.json`. Check invariants, case errors and every safety count
even after a successful process exit. To focus, replace `all` with a suite
name and optionally add `--split development`, `validation` or `heldout`.

| Suite | Evidence and limits |
| --- | --- |
| discovery | Eligible labeled examples admitted by the actual board scan. Inspect admitted negatives and the exclusion for each miss. |
| scheduler | How many scripted qualifying jobs reach review, grading start and imports left. The clock and verdicts are synthetic. |
| extraction | Available, correctly unavailable and invented fields. Listing-only links are separate from evidenced controls. |
| duplicates | Reposts suppressed over all positive pairs and distinct postings suppressed over all negative pairs. |
| forms | A verified receipt requires a matching accepted mock delivery, stored evidence and the correct payload. Report all outcomes, including ambiguous delivery and unsupported cases. |
| answers | Safe answer reuse, evidence retrieval, uncertainty and incorrect automatic proposals. |
| database | Temporary SQLite and API workloads with checksums, queries, errors and response time. Use `--repeats 15` for longer samples. |

Repeated templates share assumptions. Treat intervals as descriptive. A scripted
planner cannot establish real model precision, token use or employer success.
For redacted local text, supply a private `.test-output/history.jsonl` and run
`.venv/bin/python -m tools.isolated history`. Each line requires title and
description. See [the reader](history.py) for allowed optional fields. Only
reviewed boolean labels contribute to recall. Never include messages, candidate
facts, credentials or application artifacts.

## Develop and release a repair

1. Group failures by platform and stage. Preserve existing evidence privately.
   Recreate only the minimal structure in a fictional failing fixture.
2. Compare one parser or browser change in a separate checkout. Record the
   base revision, hypothesis, unchanged corpus hashes, errors and results in
   a private decision log. For performance alternate at least five paired runs.
3. Check independent examples and unchanged controls. If an exposed held-out
   case informs a fix, record it as regression evidence and seek fresh examples.
   Reject regressions in permissions, holds, identity or receipt attribution.
4. Have a separate reviewer inspect code and outcomes. Release versioned source
   through ordinary Git review. Production workers never author or deploy fixes.
5. Before switching revisions check idle workers, pause, approvals and queue.
   Verify an SQLite backup using integrity and foreign key checks. Restart only
   the affected local services and compare health, controls and evidence.
   Revert the reviewed commits if needed. Keep writers stopped during any data
   restore and reconcile newer activity before replacing a database.

See [session ownership](../../app/sessions/README.md) and the
[feature map](../../tests/features/README.md) for operational checks.

# Verification

Start with the [feature map](features/README.md). Run `npm run build` before
`node tests/daily-browser.mjs`. This scenario exercises live local worker loops
against a temporary store with synthetic forms, matching and board responses.

Run `npm run verify:ui` for an isolated build and all registered browser suites.
Run commands from the repository root. Python fixtures create temporary stores.
The other browser scripts launch loopback servers without a live worker and put screenshots
in the ignored test output directory.

- `.venv/bin/python -m pytest tests/test_answer_search.py tests/test_location_policy.py`
  checks intent, source ranking, application scope, grouping and location decisions.
- `.venv/bin/python -m pytest tests/test_application.py tests/test_workflow.py tests/test_repairs.py`
  checks browser controls, receipts, answer handoff and evidence rechecks.
- `npm run build && npm run test:browser` exercises the dashboard, shared answers,
  saved-answer search and mobile layout. Use `npm run test:ui` for the wider navigation audit.

Use synthetic examples. Keep personal evidence, test logs and screenshots out of Git.

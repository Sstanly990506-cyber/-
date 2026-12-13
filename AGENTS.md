# Development workflow

- Use one agent by default. Read docs/MODULE_INDEX.md, inspect the relevant diff and locate functions with targeted searches. Reuse existing helpers and tests. Keep logs and context small.
- Work on a branch. Reproduce the behavior with synthetic data, make a reversible change and test its failure paths. Commit tested batches independently. Record the next task and evidence privately.
- Use a temporary APP_DATA_DIR, an empty DATABASE_URL for file-mode tests, and disposable databases for integration tests. Mock external providers. Never commit credentials, customer records or private reviews.
- Preserve account and customer isolation, financial authorization, version checks, atomic order and receivable changes, synchronization cursors and draft recovery.
- Run focused tests per change. At integration run Python discovery, Node behavior tests, the frontend build and browser workflows from .github/workflows/ci.yml. Report skipped tests separately.
- Production access, data changes, external messaging, publishing, deployment and merging require explicit authorization.

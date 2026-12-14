# SANQING-OPS low-context handoff and modularization
Snapshot: 2026-12-14. Read docs/pmo-handoff.json for exact heads; check live refs and CI before proceeding. Main remains untouched. No final acceptance is implied.

## First steps (no repeated repository scan)
- Read this file and docs/PMO_INTEGRATION_AUDIT_20261214.md. Group 06 has AGENTS.md, docs/ENGINEERING_MAP.md, tools/engineering_check.mjs, tools/handoff_audit.mjs. Reuse these rather than creating competing tools.
- Finance descendant a7089f9 contains both corrective branches; do not apply original finance and its descendants independently.
- 108 unique changed paths, nine shared. Eight prior conservative overlap candidates in records.py/service.py; refresh audit for finance descendant. Pairwise clean does not imply integrated runtime correctness.
- Fetch refs, confirm main and group heads against manifest. Run tools/integration_overlap.py with the pinned base and all six heads. Use isolated integration branch/worktree. No production data, main merge or deploy.
- Locate Python definitions without dumping source: python tools/pmo_symbol_index.py api/records.py api/service.py --symbol finance --ref a7089f99f9c893cee459b322012392c543f835ba
- Omit --ref to index the current working tree. No match exits 1, invalid input exits 2. Only top-level Python definitions/classes are indexed; inspect callers and imports as needed. Use rg -n for JavaScript until an equivalent AST-based index is available.
- Existing CI must pass at the combined head; targeted tests only accelerate iteration.

## Modularization backlog (proposed, not implemented)
Measured main: records.py 1789 lines, service.py 1130, js/store.js 1394, js/main.js 841, order_service.py 168. Finance candidate: records.py 1882, service.py 1138. The four priority files sum to 5255 lines using finance candidate backend and main frontend. Line counts are not token counts.
1. P0 after integration: extract records.py finance read queries (finance_entry_records, finance_invoice_records, finance_overview_rows, statement_records) into a finance query module. Preserve existing public imports and patch points, especially records.storage, snapshot_entities and lock state. Existing finance modules may already own part of this work; inspect before naming new modules.
2. P0: isolate backup validation/export/restore and LINE read queries into focused modules, sharing the existing record storage and transaction boundary. Do not duplicate locks, schema initialization or mutable state. Leave write_record_batch atomic until ledger/permission/version tests pass.
3. P0: service.py: move narrow domain handlers into existing finance, backup, inventory and LINE service modules, retaining route compatibility and permission checks. Separate structural moves from behavioral changes.
4. P0: js/store.js: separate sync transport, cache, mutation queue and session-reset behavior only after security/performance changes integrate. Retain exports, ordering, offline semantics and cache invalidation.
5. P1: js/main.js: split startup, navigation and event wiring where safe. order_service.py already small; no split merely for line count.
6. Acceptance per extraction: compare public API, callers, mocks, tests; test Python/PostgreSQL, Node, frontend build, Chromium/WebKit. Measure context read volume for same task before/after; never claim a guaranteed token saving.
Do not mechanically split shared files before integrating six workstreams: it creates avoidable merge conflicts. Keep the index current and use one small refactor per commit.

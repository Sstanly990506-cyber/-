# PMO integration audit — 2026-12-14

Status: pre-integration; no production authorization, no main merge, no application integration test.

## Pinned snapshot

Common base: 1fa2f19b5d0c8219b7cc66dc234ba0269c36a0be. GitHub comparisons independently show all six heads ahead of this base and zero behind.

| Group | Exact head | Ahead | Latest workflow evidence at review |
|---|---|---:|---|
| 01 | 2bceb8a13fbb0e268c7df7165ce0fd8f91ec189c | 41 | Draft PR #127 created to request isolated CI; no success claimed |
| 02 | 27d3ce63a6e82b6e289d0f53e8b96a008d3655c7 | 9 | Security checks 49254177502 in progress at review |
| 03 | 1e809d656d8006b036983abb688cefc028ff2b93 | 28 | PR CI passed |
| 04 | 3e48cba2a38724ad2cc7cc5e05b60c2590aa8711 | 4 | PR CI and isolated performance smoke passed |
| 05 | ce11393fac51f3e95511807eefd0803c537897e5 | 27 | Isolated backup recovery passed |
| 06 | 31bcfc801c49d637eac94708d4b73fe915da2603 | 6 | PR CI passed |

## Shared paths (9)

- api/records.py: 01, 02, 03, 04
- api/service.py: 01, 02, 03
- api/order_service.py: 01, 03
- api/routes.py: 02, 03, 06
- api/_common.py, api/http_server.py, api_server.py: 02, 06
- js/main.js, js/store.js: 02, 04

## P0 line-level source comparison (8 potential collisions across two files)

Zero-based base offsets, half-open intervals; equal endpoints indicate insertions. Compared complete source text fetched at the pinned refs, using an edit reconstruction check. These are conservative review candidates, not actual Git merge conflict results.

| Path | Groups | Base offsets | Review requirement |
|---|---|---|---|
| records.py | 01/03 | [13,14] / [14,14] | Preserve both finance and inventory imports |
| records.py | 01/03 | [1154,1155] / [1154,1155] | Preserve both payment_event_key and inventory_actor in atomic write signature and callers |
| records.py | 01/03 | [1282,1282] / [1282,1282] | Preserve finance payment ID tracking and inventory actor transaction context |
| records.py | 01/03 | [1773,1778] / [1777,1778] | Combine finance summary and inventory decimal calculation; verify full-data semantics |
| records.py | 02/03 | [1381,1381] / [1381,1381] | Preserve security audit and inventory movement in local delete transaction |
| service.py | 01/02 | [716,718] / [716,717] | Preserve account/finance authorization and payment workflow; review actor propagation |
| service.py | 02/03 | [383,384] / [383,384] | Preserve inventory write authorization and authenticated actor propagation |
| service.py | 02/03 | [474,475] / [474,475] | Preserve entity write authorization and authenticated actor on delete |

## Repeatable gate

tools/integration_overlap.py compares pinned Git refs against a common base, reports shared paths and conservative line collisions and can exit nonzero on overlap. Five unit tests passed locally in disposable Git repositories. It has not been run on the full repository checkout because the sandbox cannot resolve github.com; the exact real-repo source comparison above used the GitHub connector independently. All nine shared files have now received line review at the pinned heads; even non-overlapping edits may conflict semantically. No branch was merged.

Before integration: fetch all refs, verify base/heads and CI; run the audit against all six exact SHAs; use a separate integration worktree; preserve stronger write checks and all ledger/audit effects; run full Python/PostgreSQL, JS, browser, payment concurrency, stock movement and backup recovery regression suites using fixtures. Do not promote to main or deploy without explicit approval.

## Follow-up: remaining seven shared files

Complete source comparison with edit reconstruction validation found zero additional direct overlapping edit candidates in the following paths (group: edit count):

| Path | Edit counts | Additional overlap candidates |
|---|---|---:|
| api/order_service.py | 01:2, 03:3 | 0 |
| api/routes.py | 02:5, 03:4, 06:1 | 0 |
| api/_common.py | 02:4, 06:2 | 0 |
| api/http_server.py | 02:8, 06:2 | 0 |
| api_server.py | 02:7, 06:2 | 0 |
| js/main.js | 02:4, 04:5 | 0 |
| js/store.js | 02:8, 04:13 | 0 |

Totals: 9/9 shared files reviewed; 8 conservative overlap candidates across records.py and service.py remain. This is not an actual merge or runtime validation. In particular, verify write authorization and session behavior with polling/reconnect changes, route compatibility and error handling, and order completion with payment snapshot plus inventory ledger.

Finance initial CI #127, run 49256074019: 517 tests, 6 errors, 3 skipped. All six reported errors stem from missing financeClosures search mapping during backup export. Separate corrective PR #128 head 1f9875dd4b390c9b811569ea6b8ac29f68ff44e6 adds explicit mapping and populated closure export regression; CI run 49256822297 in progress at this check. No merge approved.

# Website performance, tasks 31–40

Development branch only. No production migrations or deployments.

- 31–32: mobile Chromium benchmark now records cold navigation/login-to-orders durations, nearest-rank P50/P95/P99 and completed same-origin API/script resource counts and bytes. Use at least 100 runs when interpreting P99; five runs are a smoke sample, not an SLA. Run python tools/measure_mobile_login.py --runs 5 (or --remember). No real accounts are used.
- 33,35: cap legacy bulk writes at four per browser batch. Keep original payload/optimistic version and attempt all records unless authorization changes. Already-started requests cannot be recalled; queued old-session writes stop. Existing server pools are four write + two read connections per process, not a global serverless limit.
- 36: foreground polling keeps the existing 3-second active/6-second quiet cadence. Offline or hidden tabs skip polling; online and visibility events catch up, reusing an existing in-flight pull. SSE cancels on offline and no stale retry is scheduled.
- 34,37: optional pagination indexes plus synthetic PostgreSQL test with 50,000 visible orders, equal timestamps, deleted records, mixed statuses and unrelated customers. It prints actual EXPLAIN ANALYZE BUFFERS JSON before and after candidate indexes and checks the existing list implementation. The temporary-table test does not change permanent schema. Real query plans, network latency and index storage/write overhead must be evaluated before installing the standalone SQL. Never apply it automatically.
- 38: dashboard updates only changed text/attributes and skips periodic redraw while hidden. Existing visible-page and order-row rendering remain unchanged.
- 39–40: clean generated dist before build; local browser API latency reports percentiles, grouped by module and available server timing, excluding SSE. Browser cache, CDN and real environment baseline still require validation.

Run existing CI (Python, Node, browser smoke), and specifically:
- node --experimental-vm-modules --test tests/store_sync.test.mjs tests/api_timing.test.mjs tests/build_frontend.test.mjs
- python -m unittest discover -s tests -p 'test_mobile_benchmark_summary.py'
- python -m unittest discover -s tests -p 'test_pagination_performance.py' (disposable AUDIT_TEST_DATABASE_URL only)
- python tests/dashboard_sync_browser_smoke.py
- python tools/measure_mobile_login.py --runs 5

No speedup percentages are claimed until measured; real four-user network, CDN and iPhone acceptance remain separate.

Follow-up CI: the original offline browser smoke expected a failed request, which conflicts with pausing offline polling. It now checks zero new poll requests over 6.5 seconds and a successful reconnect, plus unchanged dashboard cards producing zero DOM mutations. The explicit timestamp upper bound preserves keyset order and may improve index access; the fixture compares the old and new predicates. A dedicated isolated performance workflow measures five mobile runs and four synthetic browser accounts. No production data or deployment is involved.


## Verified evidence for the implementation at 81f067c

- Full CI run 49248153571: Python 494 total (491 passed, 3 unrelated local-engine skips), Node 154/154, asset build, Chromium (including desktop/mobile offline recovery and dashboard DOM regression), and WebKit all successful.
- Performance run 49248153951: five mobile samples, P50/P95/P99 ms: startup 1464/2046/2046; login to dashboard 202/256/256; login to usable orders 540/642/642. Startup median: 41 JS resource entries, 572807 bytes; login to orders: 7 API requests, 39345 transferred bytes (completed same-origin resource entries only).
- Four distinct fixture accounts each create one order in a temporary loopback server. All four orders appear exactly once in each client's list within 2340 ms, one recorded change-feed request per client. This is not production concurrency or resource monitoring.
- PostgreSQL 50k order fixture, single-run execution times (ms):

| Query | Existing indexes | Candidate indexes |
| --- | ---: | ---: |
| First page | 0.154 | 0.041 |
| Status filter | 0.345 | 0.037 |
| Previous deep cursor predicate | 2.462 | 2.313 |
| Revised bounded cursor predicate | 0.049 | 0.038 |
| Count | 5.543 | 4.806 |

The same indexed fixture returns identical records for the old/new cursor predicate; the new predicate takes 0.038 ms versus 2.313 ms for the previous predicate (98.4% reduction for this sample). This is not a production latency guarantee. A whole-list count is still a sequential scan. Do not deploy candidate indexes without separately reviewing write overhead and plans.

## Codex handoff — only remaining work

Base branch: perf/tasks-31-40-20261214. Draft PR #125. Start from its latest verified commit, not main; preserve other teams' branches. Do not merge, promote, apply production migrations or use real customer records in fixtures.

1. Tasks 31–33: on an authorized isolated staging clone, capture cold/warm navigation and login with the actual deployment network and fingerprinted dist. Compare request counts, transfer bytes and API duplication with the baseline. The 41 startup JS resources include resource timing entries rather than necessarily 41 unique downloads. Further lazy loading must preserve demo/local AI, auth restore, order drafting, permission boundaries and keyboard navigation. Use repeated measurements; do not claim speedups from five-run smoke samples.
2. Tasks 34–35 and 37: on a disposable PostgreSQL clone with representative distribution, measure EXPLAIN ANALYZE BUFFERS for first/deep pages, status and text filters, count, and order writes. Compare candidate indexes with current schema; assess index size, write amplification and pool saturation with four clients. Measure per-process pools and total connections across serverless instances. Prepare a migration and rollback proposal for DBA approval, do not execute on production.
3. Tasks 36,38: verify on actual authorized iPhone Safari and desktop devices with four separate fixture accounts, reconnect, background/foreground, optional SSE, duplicate request count, DOM churn and sync delay. Browser simulation is already covered.
4. Task 39: in an approved isolated deployment, compare two builds with changed/deleted assets and an already-open browser tab, verify HTML and asset cache headers, fingerprint changes and stale-cache recovery on Safari/CDN. Do not change production cache policy or purge production CDN without approval.
5. Task 40: collect a representative staging baseline (at least 100 samples per key operation; more for P99 confidence), document P50/P95/P99, errors, request volume and CPU/memory/DB connection observations. Propose monitoring/alert budgets based on evidence. Keep timing aggregation free of identifiers, URLs, query strings, credentials and request bodies. Existing local UI retains at most 200 samples, not a fleet-wide monitoring service.

Run the complete existing CI and the dedicated performance workflow on any changed commit. Report exact commit, commands, counts/skips, failures, measurements and remaining authorization blockers. Formal production acceptance is not granted by this handoff.

The next commit adds a real-browser check of the existing latency report UI, aggregate-only output and logout reset. Its CI is separate from the already verified 81f067c evidence above.

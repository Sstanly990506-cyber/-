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

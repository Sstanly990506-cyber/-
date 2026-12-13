# 開發導航

| 功能 | 入口及共用程式 | 最先執行的測試 |
|---|---|---|
| HTTP 與登入 | api_server.py、api/http_server.py 共用 api/routes.py、api/_common.py、api/service.py，帳號由 api/storage.py 管理 | tests/test_login_join.py、tests/test_remember_session.py |
| 工單 | js/orders.js、js/order-persistence.js、api/order_service.py、api/records.py | tests/test_audit_postgres.py、tests/order_save_browser_smoke.py |
| 估價與財務 | js/pricing.js、api/pricing.py、api/finance_service.py、api/finance_amounts.py | tests/test_pricing.py、tests/finance_fixes.test.mjs |
| 同步及快取 | js/store.js、js/api-read.js、api/realtime.py | tests/store_sync.test.mjs、tests/dashboard_sync_browser_smoke.py |
| 設定與維護 | js/settings.js、api/settings_store.py、api/backup_service.py、api/migrate.py | tests/test_audit_fixes.py、tests/backup_browser_smoke.py |
| 庫存與檔案 | js/inventory.js、js/csv.js、js/shared.js、api/log_service.py | tests/csv.test.mjs、tests/inventory_import_browser_smoke.py |
| LINE 與辨識 | api/line_bot.py、api/line_event_receipts.py、api/ai_orders.py、api/recognition_jobs.py | tests/test_line_end_to_end.py、tests/test_ai_orders.py |
| 車趟 | js/trips.js、api/trip_optimizer.py | tests/test_operations_fixes.py、tools/check_trip_workload.py |

建置入口為 tools/build_frontend.mjs。完整測試矩陣見 .github/workflows/ci.yml。維護 API 的部分契約見 maintenance.openapi.json。

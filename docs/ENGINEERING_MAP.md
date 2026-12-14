# 模組索引（工程任務 53）

基準：1fa2f19b5d0c8219b7cc66dc234ba0269c36a0be。以下是導覽，不代表完整呼叫圖或權限證明；異動前仍須檢查實際 import、route 與測試。

| 領域 | 入口及邊界 | 相關測試入口 |
| --- | --- | --- |
| 啟動／HTTP | api_server.py, api/index.py, api/http_server.py, api/routes.py, api/_common.py | test_service.py, test_static_structure.py |
| 登入／工作階段 | api/service.py, api/remember_session.py, js/browser-session.js | test_login_join.py, test_remember_session.py, account_identity.test.mjs, remember_browser_smoke.py |
| 資料／同步 | api/records.py, api/storage.py, api/migrate.py, js/store.js, js/save-queue.js | test_records.py, test_audit_postgres.py, test_connection_pool.py, store_sync.test.mjs |
| 工單／報價 | api/order_service.py, api/pricing.py, js/orders.js, js/order-persistence.js, js/pricing.js | test_pricing.py, test_order_reconcile_api.py, order_save_browser_smoke.py |
| 財務 | api/finance_amounts.py, api/finance_service.py, api/finance_reports.py, api/finance_overview.py, js/finance.js, js/monthly-statement.js | finance_fixes.test.mjs, monthly_statement.test.mjs, test_finance_customer_reconciliation.py, finance_browser_smoke.py |
| 客戶／庫存 | api/service.py, api/records.py, js/customers.js, js/customer-directory.js, js/inventory.js | test_operations_fixes.py, customer_role_hint.test.mjs, inventory_import_browser_smoke.py |
| LINE | api/line_bot.py, api/line_commands.py, api/line_reads.py, api/line_tasks.py, js/line-push.js, js/notifications.js | test_line_end_to_end.py, test_line_tasks.py, line_tasks_ui.test.mjs, line_browser_smoke.py |
| AI | api/ai_orders.py, api/local_ai.py, companion_server.py, js/orders-ai.js, js/local-ai.js | test_ai_orders.py, test_local_ai.py, test_companion.py, order_ai_corrections.test.mjs |
| 協作 | api/presence.py, api/realtime.py, js/presence.js | test_presence.py, presence.test.mjs, dashboard_sync_browser_smoke.py |
| 車趟 | api/trip_optimizer.py, api/service.py, js/trips.js, js/trips/ | trips_state.test.mjs, test_operations_fixes.py |
| 稽核／備份 | api/log_service.py, api/backup_archive.py, api/backup_service.py, tools/backup_offsite.sh | test_audit_fixes.py, test_audit_postgres.py, backup_browser_smoke.py |
| 介面／建置 | index.html, views/app-shell.html, js/main.js, js/view-loader.js, tools/build_frontend.mjs | navigation.test.mjs, test_static_structure.py, CI frontend build |

閱讀順序：任務摘要 → 對應入口 → 直接依賴 → 既有測試 → Git diff。改動共享入口或資料層，必須擴大測試範圍。路由實際定義見 api/routes.py 及兩個 HTTP 入口；不要以本表取代原始碼。

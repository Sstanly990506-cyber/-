# 開發導航

| 功能 | 入口及共用程式 | 最先執行的測試 |
|---|---|---|
| HTTP 與登入 | api_server.py、api/http_server.py 共用 api/routes.py、api/_common.py、api/service.py，帳號由 api/storage.py 管理 | tests/test_login_join.py、tests/test_remember_session.py、tests/test_json_parser.py、tests/test_request_limits.py |
| 工單 | js/orders.js、js/order-persistence.js、api/order_service.py、api/records.py | tests/test_audit_postgres.py、tests/order_save_browser_smoke.py |
| 估價與財務 | js/pricing.js、api/pricing.py、api/finance_service.py、api/finance_amounts.py | tests/test_pricing_parity.py、tests/pricing_parity.test.mjs、tests/test_finance_customer_reconciliation.py、tests/finance_fixes.test.mjs |
| 同步及快取 | js/store.js、js/api-read.js、api/realtime.py | tests/store_sync.test.mjs、tests/dashboard_sync_browser_smoke.py、tests/save_queue_lock.test.mjs、tests/presence.test.mjs |
| 設定與維護 | js/settings.js、api/settings_store.py、api/backup_service.py、api/migrate.py | tests/test_audit_fixes.py、tests/backup_browser_smoke.py |
| 庫存與檔案 | js/inventory.js、js/csv.js、js/shared.js、api/log_service.py | tests/csv.test.mjs、tests/inventory_import_browser_smoke.py、tests/test_records.py、tests/test_audit_fixes.py |
| LINE 與辨識 | api/line_bot.py、api/line_event_receipts.py、api/ai_orders.py、api/recognition_jobs.py | tests/test_line_end_to_end.py、tests/test_line_customer_flow.py、tests/test_ai_orders.py、tests/test_recognition_scope.py |
| 車趟 | js/trips.js、api/trip_optimizer.py | tests/test_operations_fixes.py、tools/check_trip_workload.py |

建置入口為 tools/build_frontend.mjs。完整測試矩陣見 .github/workflows/ci.yml。維護 API 的部分契約見 maintenance.openapi.json。

## 工程驗收導航

- 資料版本：`api/_common.py` 的 `parse_record_version` 供工單、通用記錄刪除及財務操作使用；合法版本為非負整數或十進位整數字串，不接受布林或浮點數。回歸案例在 `tests/test_audit_fixes.py` 與 `tests/test_json_parser.py`。
- 庫存同步：`js/store.js` 負責摘要失效與重讀；失敗或過期回應不得顯示為最新總量。回歸案例在 `tests/store_sync.test.mjs`。
- 離線保存：`js/save-queue.js` 使用每筆記錄的共享鎖、操作 ID 及版本核對。先執行 `tests/save_queue_lock.test.mjs`，再以瀏覽器測試真實儲存與重新登入。
- 報價共用 fixtures：`tests/fixtures/pricing_parity.json` 同時由 Python 與 JavaScript 測試讀取。變更計價時同時維護兩端。

- 庫存異動：`api/inventory_history.py` 計算品項換算、進出料、盤點與低庫存事件；`api/service.py` 負責授權、版本及原子提交；`js/inventory.js` 提供品項異動及歷史視窗。先測 `tests/test_audit_fixes.py`、`tests/test_audit_postgres.py`，再測庫存瀏覽器流程。

- 財務流水帳：`api/finance_movements.py` 保存已觀察到的累計變更與分次收付款；`api/finance_service.py` 負責版本驗證；`js/finance.js` 流水帳視窗可查找已結清款項並退款。測試 `tests/test_audit_fixes.py`、`tests/test_audit_postgres.py`、`tests/finance_browser_smoke.py`。

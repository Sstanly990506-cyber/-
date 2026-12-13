# 同步、復原與備份驗收（2026-12-13）

本文件更新原 30 項進度的第 2、4、11、27 項。僅使用暫存測試環境。

## 同步

Flask 服務在 SANQING_SSE=1 時開放 /api/live。每條串流使用 Bearer 驗證，40 秒後重連，10 秒心跳。只廣播有變動的信號，各帳號依既有權限拉取增量。未登入、背景頁面與離線不維持串流。原輪詢涵蓋重連空檔和沒有經過 write_record_batch 的操作。停用時端點回傳 204。內建 HTTP 入口維持輪詢。

每個 Flask 程序共用一條 PostgreSQL LISTEN 連線，所有寫入程序都須開啟相同開關。若一般連線使用交易池，必須另給 SANQING_LISTEN_URL 直連相同資料庫。正式啟用前需核對代理緩衝、串流時限、連線配額、常駐執行緒支援與費用。Vercel 尚未實測，開關預設關閉。若串流異常，關閉開關並重新啟動服務。

## 版本復原

管理員在「系統設定 → 系統維護與備份 → 工單版本復原」輸入目前完整工號，在最近 30 筆快照中查看有差異的版本，再按復原並確認。從結構版本 8 起，批次寫入已存在工單前，在同一交易保存舊資料。沒有補造先前版本。只回復列出的業務欄位，保留現有排序、識別碼及伺服器管理的時間規則。復原也會保存目前版本。版本已變、重號、影響已收款或人工調整帳款時停止。工單快照只在資料庫完整備份內，系統 JSON 匯出不包含版本表。整批還原工單後，先前 PostgreSQL 歷史會封存。30 筆為顯示上限，歷史未自動清除，需監測容量。

## 備份

tools/backup_offsite.sh 使用 pg_dump 自訂格式串流給 GPG 加密，僅在暫存目錄落地密文。rclone 以不覆寫模式上傳，再完整讀回比對。這會產生下載流量。工具不會清理遠端檔案。備份範圍是指定的單一 PostgreSQL 資料庫，不含外部物件、平台設定或叢集角色。

tools/systemd/ 內的排程範本設定台北時間每日 02:00，未安裝或啟用。需要獨立主機、受限服務帳號 sanqing-backup、相符版本的 PostgreSQL 工具、GPG 公鑰、rclone 設定和獨立儲存空間。/etc/sanqing/backup.env 供服務管理員設定 PGHOST、PGDATABASE、PGUSER、PGPASSFILE、PGSSLMODE、GNUPGHOME、BACKUP_FINGERPRINT、RCLONE_CONFIG、BACKUP_REMOTE。私鑰分開保管。正式啟用前確認保留期、失敗告警與異地還原演練，勿將秘密提交到程式庫。

## 重跑驗證

- 設定空白 DATABASE_URL，執行 SANQING_SSE=1 python tests/order_save_browser_smoke.py。兩個 Chromium 工作階段，接收端停用三秒輪詢，確認新單和版本復原。獨立 PostgreSQL 連線另以 tests/test_audit_postgres.py 驗證交易通知。
- 使用非 root 帳號，在包含 PostgreSQL 工具、GPG、OpenSSL 及 rclone 的隔離環境執行 bash tests/isolated_backup_benchmark.sh。只建立暫時 Unix socket 和模擬目的地。5 萬工單和 5 萬應收款，4 個連線各 25 筆交易，每筆含 3 次精確查詢。加索引前平均 98.790 ms，後 0.761 ms，均 100/100 成功。此為本機特定查詢結果，無法推算正式站儲存耗時。加密後下載、解密並還原至空資料庫，依主鍵排序的全表 SHA-256 相符。
- 正式資料庫尚未執行任何變更。實機需在隔離測試站使用虛構帳號，另以 iPhone Safari 測試雙擊長按排序、重新整理後順序、相機上傳、飛航模式保存草稿與復線補送、另一裝置同步，以及切回背景後恢復。

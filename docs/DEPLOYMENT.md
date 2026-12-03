# 部署

## 本機集中式模式

```bash
python api_server.py --host 127.0.0.1 --port 4173
```

未設定 `DATABASE_URL` 時，資料會儲存在 `APP_DATA_DIR` 或預設資料目錄。本機 JSON 適合開發與少量資料，不建議用於大量資料或多人正式環境。

## 區域網路模式

只在可信任的內部網路中使用：

```bash
python api_server.py --host 0.0.0.0 --port 4173
```

手機與電腦必須連接同一個 Wi-Fi，並使用主機的區域網路 IP。

## 正式環境 / PostgreSQL

1. 建立 PostgreSQL 資料庫。
2. 設定 `DATABASE_URL` 與 `APP_SESSION_SECRET`。
3. 設定各初始化帳號密碼。
4. 部署後檢查 `/api/health`。
5. 第一次啟動會建立 `app_records` 與索引，並自動遷移舊版資料。
6. 定期備份資料庫，並監控 API 延遲、資料庫 CPU、記憶體與儲存空間。

可先執行 `python -m api.migrate` 建立資料表和索引。舊工單與 LINE 群組的客戶關聯可先用
`python -m api.migrate --customer-links` 預覽。確認備份及比對結果後，加上 `--apply` 寫入唯一吻合的客戶 ID。
有填寫名稱但無法匹配或遇到同名客戶的項目會留在輸出中供人工核對。重新綁定 LINE 群組前可先完成這項遷移。
只具備網站管理員登入時，可用 `GET /api/admin/customer-links` 取得預覽。核對結果後，向同一路徑 `POST` 並送出預覽回傳的 `preview`。若比對結果已改變，系統會回傳 `409`，需要重新預覽。

有獨立遷移步驟的部署可設 `APP_REQUIRE_RECORD_SCHEMA=1`。啟動時只核對營運資料表版本，資料表更新由遷移指令負責。首次部署或升級時先執行遷移，再切換流量。

Vercel 用 `node tools/build_frontend.mjs` 產生 `dist/`，靜態檔版本依建置內容計算。資料查詢連線與寫入連線都使用同一個 PostgreSQL 主庫，每個應用程式程序最多保留兩條查詢連線及四條一般連線。

大量資料與壓力測試原則請見 [CAPACITY.md](CAPACITY.md)，完整安全設定請閱讀 [SECURITY.md](SECURITY.md)。

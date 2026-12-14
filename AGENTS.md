# SANQING-OPS 工程協作入口

- 先確認任務編號、分支、基準 commit；執行 git status，保留別人的變更。
- 先讀 docs/ENGINEERING_MAP.md 中對應模組和測試，再依需要讀取原始碼，不必每次讀完整儲存庫。
- Flask / 原生 JavaScript / PostgreSQL（開發可用隔離 JSON）；Python 3.12、Node 22。
- 資料存取走既有 records/storage 邊界；權限、金額、交易、同步不可因重構改變行為。
- 快速迭代：node tools/engineering_check.mjs plan <changed-path> ...；不確定時全量測試。
- 合併前執行既有 CI 全套 Python、Node、frontend build、Chromium、WebKit；選擇性測試不得代替 CI。
- 不使用正式資料或金鑰進行測試；不得未經授權合併、部署、執行正式資料遷移或還原。
- 交接記錄任務 ID、base SHA、head SHA、實際 diff 檔案、測試結果、風險及未完成事項。
- 工程追蹤與驗收：docs/ENGINEERING_49_60.md。

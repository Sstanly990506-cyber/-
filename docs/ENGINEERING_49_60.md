# 工程改善 49–60：初始交付與驗收規則

基準 commit：1fa2f19b5d0c8219b7cc66dc234ba0269c36a0be。
本文件記錄本批交付範圍，不覆蓋既有 46 項驗收編號，不宣稱其他分支的成果。

| ID | 現況及本輪交付 | 尚需驗收／風險 |
| --- | --- | --- |
| 49 | 已有 api/_common.py 與共用前端工具；優先找出重複行為再抽取 | 尚未比較實際重複邏輯或修改營運程式；需回歸測試 |
| 50 | 模組索引揭露 HTTP → route → service → records → storage 邊界 | api/records.py、api/service.py、api/line_bot.py、js/store.js 等大型共享模組仍須分段審查，避免跨任務衝突 |
| 51 | 新增工程工具測試；既有 tests 含 Python、Node、瀏覽器及 PostgreSQL 併發 | 未量測全站 coverage，也未宣稱補齊營運邊界 |
| 52 | 新增 plan：測試檔與明確葉節點可快速選測，未知及核心檔案回到全量 | 需量測節省時間；里程碑仍跑既有全套 CI |
| 53 | 新增 ENGINEERING_MAP.md | 後續模組變更同步更新索引 |
| 54 | 新增精簡 AGENTS.md | 尚未量測 AI token 差異 |
| 55 | 交接格式要求任務、SHA、diff、測試、風險；verify 可核對 Git 差異 | 主控仍需維護跨分支唯一任務指派；不可用本文件假造歷史測試 |
| 56 | 以下技術債清單及風險分級 | 需主控確認負責人、排程與修復 commit |
| 57 | verify 自動核對交接 JSON 與實際 Git commit/diff | 測試紀錄的真實性仍須 CI 日誌；不驗證 zip、資料庫備份或外部附件 |
| 58 | 保留既有 CI，新增合併與回滾清單 | main 未開啟 branch protection；未修改遠端規則或部署 |
| 59 | probe 支援匿名 /api/health 成功率、延遲及超時 | 僅合成探測，不等同全 API 錯誤率；資源與告警需正式監控平台 |
| 60 | 新增 .nvmrc，與 CI Node 22 一致；既有 Python 3.12 與三個直接依賴固定版本 | 仍缺完整傳遞依賴鎖、精確 runtime patch、瀏覽器版本及各 OS 一致性驗證 |

## 技術債初始登記

| Debt ID | 風險 | 證據／影響 | 改善及驗收 |
| --- | --- | --- | --- |
| TD-01 | P1 | main 未強制 CI；可能繞過品質門檻 | 主控批准後設定 required checks，演練拒絕未通過 PR |
| TD-02 | P1 | records/service/line_bot 為共享大型模組，變更影響面待確認 | 建立 characterization tests、按職責拆分，驗證舊 API 與 DB 行為 |
| TD-03 | P1 | CI 尚無整體覆蓋率門檻或時間基準 | 先收集覆蓋率、各 job 耗時，再決定不破壞驗收的門檻 |
| TD-04 | P1 | health 與 admin capacity 已存在，但未證明有集中告警 | 接入正式平台，驗證 5xx、p95、CPU、記憶體、DB 連線及告警 |
| TD-05 | P2 | CI playwright 未固定版本，Python 間接依賴未鎖 | 建立跨平台可重建的鎖檔，確認安全更新流程 |

## 開發與交接

快速迭代：`node tools/engineering_check.mjs plan js/money.js`。無法確定影響面、變更共用層、刪除測試時，必須全量。命令僅輸出建議，不自動執行測試。指定路徑應使用 `git diff --name-only <base>...HEAD` 的實際結果（含新增、刪除及重新命名影響），不可任意挑選。

交接 JSON 存在 repo 之外或提交後產生，避免 SHA 自我引用：

```json
{
  "tasks": [53, 54],
  "base": "<40-character ancestor SHA>",
  "head": "<40-character HEAD SHA>",
  "files": ["AGENTS.md", "docs/ENGINEERING_MAP.md"],
  "tests": [{"command": "node --test tests/engineering_check.test.mjs", "status": "pending", "evidence": ""}],
  "risks": ["尚未跑全量 CI"],
  "remaining": ["正式驗收"]
}
```

執行 `node tools/engineering_check.mjs verify /path/to/handoff.json`。核對成功只代表結構及 Git 差異相符，不等於測試通過或任務完成。若 tests 含 pending/failed，禁止標記完整驗收。

## CI/CD 品質門檻與回滾（未授權執行正式部署）

1. 獨立 branch + draft PR；review 實際 diff、資料庫相容性和測試。
2. 既有 CI Python/Node/build/Chromium/WebKit 全部成功後，主控核對同一 commit。正式分支應要求 CI job 為 required check，且禁止未審查直接推送；目前只建議，不變更帳號設定。
3. 部署前記錄上一個健康的部署 ID、commit、資料庫備份與 migration 相容性；確認 preview 不連正式寫入資料庫。
4. 正式部署由主控明確批准；驗證 /api/health、關鍵流程、錯誤率及延遲。若異常，停止新增流量，經授權回到最後已知健康且 DB 相容的 deployment。
5. 若資料庫已做不相容 migration，應停止並由管理者決定 forward fix 或已演練還原；不要自行覆寫正式資料。
6. 保存 CI 及部署證據；不得以健康檢查單一成功取代完整驗收。

## 監控

`node tools/engineering_check.mjs probe http://127.0.0.1:4173 --samples 3` 對既有 /api/health 進行有限次唯讀探測，輸出 JSON（成功率、p95、超時與 HTTP 狀態），任何失敗以非零退出。僅對有權測試的環境執行；正式環境不得高頻輪詢。

既有 api/_common.py 提供 Server-Timing 與慢操作日誌；admin capacity 提供部分容量／查詢資訊。正式監控待接入：Vercel/API 請求量與 5xx、p95、PostgreSQL CPU/記憶體/連線數/儲存空間。初始告警候選：5 分鐘 5xx > 1%（至少 100 次請求）、p95 > 1.5 秒持續 10 分鐘、資源超過 80% 持續 15 分鐘。這些是待基準量測調整的假設，不是已啟用告警。

## 第二輪（待同 commit CI 驗收）
- 49/50：抽取兩種 HTTP server 重複的列表 query 參數組裝，保留參數順序及預設值型別；大型服務解耦尚未完成。
- 51：新增 query adapter、多值參數、預設值、服務錯誤及監控隱私邊界測試。
- 52/58：核心、Chromium、WebKit 並行，保留 test 聚合門檻；主分支保護仍未變更。
- 59：APP_API_METRICS=1 啟用 service wrapper 結構化事件；正式集中蒐集、告警、資源監控及非 wrapper API 待接入。
- 60：依成功 CI 49073599077 日誌固定 Python 3.12.16、Node 22.23.5、Playwright 1.66.0 與觀察到的 CI Python 依賴。其他 OS 尚待驗證。
- 前次 CI 49244071980：Python 491 項整體通過、JS 152/152、建置、Chromium 通過；WebKit 工單儲存等待列表逾時。新增前景切換及診斷，沒有放寬等待或跳過測試，根因與新 CI 待確認。

### 55/57 跨組交接工具（待 CI）
`node tools/handoff_audit.mjs generate BASE_SHA 49,50,51 > /tmp/group-report.json` 從乾淨 worktree 產生實際 Git metadata，測試一律初始 pending；報告輸出到 repo 外。每組分別執行 verify 並補實際測試證據，再由主控收集各組 JSON：`node tools/handoff_audit.mjs audit /tmp/group1.json /tmp/group2.json`。重複任務編號及無效報告拒絕；共同變更檔案或不同 base 必須人工複查。此檢查不聲稱已讀取所有其他聊天，也不將同檔變更視為必然衝突。docs/engineering-tasks-49-60.json 為機器可讀的本組狀態，尚無全量驗收通過標記。

## 第三輪：修正並行 CI 建置依賴、建立覆蓋率基準
- 16995a6、5f2221b 的 core 與 WebKit 均成功；Chromium 在 line_browser_smoke.py 的 fingerprint 檢查失敗。原因：不同 CI job 使用隔離的 workspace，原本 core 產出的 dist 未傳到 Chromium。修正：Chromium job 使用相同 Node 版本自行建置，測試增加缺少 dist 的快速診斷，不跳過 fingerprint 驗證。
- 5f2221b 的 core 日誌：Python 495 項（3 skipped）、JS 155/155，包含新增真實 Git 與 loopback HTTP 整合測試。
- 新增 CI dependency consistency check 及 Python branch coverage JSON artifact。覆蓋率只代表 CI 測試程序載入的後端程式，未包含瀏覽器子程序與所有外部服務；先收集基準，不設任意通過門檻。新 CI 待確認。
- 跨組 PR 初步 Git diff 比對（同一基準 1fa2f19）：#124 與 #125 無共同檔案；#124 與 #126 共同 api/routes.py；#125 與 #126 共同 api/records.py。共同檔案不是已證實的合併衝突，須整合分支重新驗證。其他組尚未在此批比對。

### 59 離線監控統計
以具授權的日誌匯出指定時間窗，執行 `python tools/summarize_api_metrics.py /path/to/exported.log`，輸出整體及分操作請求數、5xx 錯誤率、nearest-rank p95；拒絕無效事件、不輸出原始行、空樣本不視為健康。此工具只統計已匯出的 service-wrapper 事件，不能替代正式日誌收集、資源使用、即時告警或完整 HTTP 觀測。

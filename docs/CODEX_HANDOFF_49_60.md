# Codex 交接：SANQING-OPS 49–60（未結案）
工作分支 engineering/tasks-49-60，草稿 PR #124。先 fetch，核對最新遠端 head；不要從過時的 SHA 另起重複功能。基準 main 1fa2f19b5d0c8219b7cc66dc234ba0269c36a0be。本文件不得自行標記測試成功。

## 已交付
- AGENTS.md、模組索引、技術債、任務 JSON、Git 交接與跨組重疊檢查。
- HTTP list query 共用 adapter、服務 wrapper opt-in metrics、健康探測、離線事件統計。
- 並行 CI、聚合 test 門檻、固定 CI runtime/deps、Chromium 建置依賴修正、後端 coverage baseline。
- 5f2221b 的 core：Python 495 tests（3 skipped）、JS 155/155；WebKit 成功；Chromium 因缺 dist 失敗，已提交修正，須以最新 SHA 的 CI 核驗。

## Codex 執行清單（先 P1 後 P2）
| ID | 剩餘工作與驗收 |
| --- | --- |
| 49/50 P1 | 在完整 repo 先用 characterization tests 確認 api/service.py、api/records.py、api/line_bot.py、js/store.js 的重複與耦合；列出實際 call graph，與其他組確認檔案所有權後逐步抽取，不改 API schema、權限、金額、交易或同步語意。每一小批跑相關回歸。 |
| 51 P1 | 取得最新 CI backend-coverage artifact，按模組列未覆蓋 branch；補高風險錯誤、交易、多使用者與邊界案例。另量測前端覆蓋，說明 VM/browser 計量限制。不得以刪除測試、忽略失敗或任意門檻充數。 |
| 52 P1 | 比較 main 成功 CI 49073599077 與最新成功 PR 的 wall-clock、各 job 耗時及相同測試範圍；至少重跑一次確認 WebKit 間歇問題。 |
| 53/54 P1 | 核對模組索引與實際 import/route；用相同任務及模型比較有/無索引讀檔量、token 及正確性，沒有觀測值不得聲稱節省比例。 |
| 55/57 P1 | 收集 1–10、11–20、21–30、31–40、41–48、49–60 各組最新 SHA、實際 diff 和 CI 證據；執行 handoff audit。已觀察 #124/#126 共同 api/routes.py，#125/#126 共同 api/records.py；共同檔案不等於合併衝突。另開整合 branch/worktree 演練，不合併 main。 |
| 58 P1 | 最新完整 CI 須全綠；在隔離環境演練拒絕失敗 check、部署回滾及 DB 相容性。主分支保護、正式部署和正式回滾需另行批准，不得自行變更。 |
| 59 P1 | 以授權的 staging log collector 接入 service events 與全 HTTP 指標，驗證 5xx、p95、CPU、memory、DB connections/storage、告警與低流量情境。正式環境設定需明確授權，勿使用正式敏感資料。 |
| 56 P2 | 將技術債按實際 evidence、owner、風險、驗收 commit 登記；主控確認排程。 |
| 60 P2 | 在 Windows/macOS/Linux 乾淨環境驗證 Python、Node、Playwright、平台相依及本機 AI 例外；比較 Vercel 支援版本並完成可重建的正式部署依賴鎖。不得直接修改 production runtime。 |

## 強制驗收
先 git status、fetch、核對 base/head；不得覆寫其他組。所有新增測試、完整 Python + PostgreSQL、JS、build、Chromium、WebKit 均須通過。CI skipped 項須說明理由與替代驗收。記錄 commit、修改檔案、測試證據、剩餘事項及風險。不得擅自 merge、部署、改正式資料庫、主分支保護或監控設定。若無 Codex 執行權限，保留本文件供使用者交接。

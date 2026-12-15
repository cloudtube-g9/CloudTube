# 實驗一資料（給 C 畫圖）

2026-12-15 跑的 4 輪，每輪 10 分鐘、50 位觀眾，沒有失敗的請求。
格式照 [worker/docs/design.md](../../../worker/docs/design.md) 第 10.1 節。

| 檔案 | 內容 |
|---|---|
| `exp1_requests.csv` | 每個片段請求一列，時間都是 unix 時間（秒） |
| `exp1_bandwidth.csv` | nginx 每 10 秒的平均送出頻寬（Mbps），多一欄 `run_id` |
| `exp1_runs.csv` | 每輪的起訖時間、nginx 使用時數 |

| run_id | 組別 | 最後 5 分鐘命中率 | 平均 | 中位數 | p95 |
|---|---|---|---|---|---|
| r01 | 直接讀 S3 | — | 140 ms | 132 ms | 195 ms |
| r02 | nginx 112.5 MB（50 段） | 28.8% | 104 ms | 118 ms | 179 ms |
| r03 | nginx 225 MB（100 段） | 41.6% | 93 ms | 108 ms | 194 ms |
| r04 | nginx 450 MB（200 段） | 63.4% | 88 ms | 5 ms | 581 ms |

使用時要注意：

- 用 pandas 讀 `exp1_requests.csv` 要加 `keep_default_na=False`，否則 S3 組的 `NA` 會變成空值。
- 觀眾的開始時間是 0〜60 秒隨機，不是提案的 0〜6 秒，原因見 [decisions.md](../../../docs/decisions.md) D5。
  每輪前 60 秒觀眾還在陸續進場。
- 測試影片照提案用 ffmpeg 產生，720p、3 Mbps，不是 1080p 原片。
- r04 的 p95 偏高，是因為未命中變少、nginx 到 S3 的連線閒置後被關掉，有 14% 的未命中要重新連線
  （約 690 ms，沿用連線約 130〜160 ms）；r02、r03 只有 1%。

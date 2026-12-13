# 設計決定

這份文件記錄已經確定、而且和 [proposal.pdf](proposal.pdf) 不同的設計決定。期末報告說明與提案的差異時，以這份為準。還在討論中的事項不寫進來，確定後再照同樣格式往下加。

## D1. IAM 改用 LabRole（2026-12-02）

- 相關：A
- 提案寫法：4.1 節，Web 和 Worker 各一個最小權限的 IAM Role。
- 原因：Learner Lab 不能自建 IAM Role（同學已實測）。
- 決定：Launch Template 掛現成的 `LabInstanceProfile`。報告照提案說明最小權限的設計，並說明 Lab 限制下改用 LabRole。建議 A 把建立 Role 被拒絕的畫面截圖，放進報告當依據。

## D2. CloudFront 改為自建 nginx 快取（2026-12-02）

- 相關：A、B、D
- 提案寫法：4.3 節，私有 S3 前面加 CloudFront，以 OAC 讀取。實驗一以 CloudFront 為參考線。
- 原因：Learner Lab 不能使用 CloudFront（同學已實測）。
- 決定：改用自建的 nginx 反向代理快取。nginx 經 S3 Gateway Endpoint 讀取 hls bucket，bucket policy 只允許來自這個 endpoint 的請求，取代 OAC 防止外部直接讀取。
- 連帶影響：
  - 實驗一拿掉 CloudFront 參考線，只比較 S3 和 nginx 快取（D）。
  - 影片網址改為和網站同來源的 `/videos/...` 相對路徑，contracts.md 已移除 `CLOUDFRONT_DOMAIN`。

## D3. 第 1 週直接寫 CloudFormation（2026-12-03）

- 相關：A
- 提案寫法：第 9 節時程，第 1 週以 Console 手動建置網路、ALB、Web ASG，第 2 週再寫成 CloudFormation。
- 原因：
  - 兩個 NAT Gateway 與 ALB 按小時計費，Lab session 結束後仍持續扣額度。有範本才能每天收工時刪除、隔天重建。
  - 手動建置的資源到第 2 週要刪掉以範本重建，同一套環境會建兩次、驗收兩次。
- 決定：第 1 週就以 `network.yaml` 與第 1 週版 `compute.yaml` 部署網路與 Web，AMI 以腳本建置。第 2 週照原計畫補上資料層、nginx 快取、HTTPS 與 Worker。各週內容不變，只改建置方式。

## D4. 不產生高於原片的畫質（2026-12-13）

- 相關：B、C、D
- 提案寫法：2 節功能目標 4、3 節流程，每段轉成 360p／720p／1080p 三種畫質。
- 原因：放大不會變清楚，只會多花轉檔時間與儲存空間。實測 720p 原片只轉 360p、720p 時，每段轉檔時間約為三種畫質的一半（30 秒段 27 秒對 53 秒）。
- 決定：以原片短邊判斷，低於某畫質就不產生該畫質，至少產生 360p（contracts.md 第 6 節）。1080p 以上的原片仍是三種畫質。
- 連帶影響：
  - 播放器的畫質選單依 `master.m3u8` 動態產生（B，`watch.js` 已用 `hls.levels`）。
  - 實驗一的測試影片要用 1080p 原片，才有三種畫質可比較（D）。

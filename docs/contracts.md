# 介面約定（草案 v0.1）

四個人分頭開發時，彼此程式碼碰得到的地方都定義在這裡：S3 路徑、DynamoDB 欄位、SQS 訊息、HLS 輸出格式、CloudFormation 輸出與環境變數、Web API。各模組內部怎麼寫不在本文件範圍。

這一版是供討論的草案，數值與命名都可以改。第 1 週對齊時逐節確認，確認後把該節標題後的**草案**改成**已確認**。之後要改已確認的項目，先開 PR 改這份文件，相關組員都同意後再改程式。

| 節 | 主要決定者 | 會用到的人 | 狀態 |
|---|---|---|---|
| 1. 共通規則 | 全組 | 全組 | 草案 |
| 2. 處理流程與狀態 | C | B、C | 草案 |
| 3. S3 | A | A、B、C | 草案 |
| 4. DynamoDB | B | B、C | 草案 |
| 5. SQS | C | A、C | 草案 |
| 6. HLS 輸出格式 | C | B、C | 草案 |
| 7. CloudFormation 輸出與環境變數 | A | A、B、C | 草案 |
| 8. Web API | B | B | 草案 |

實驗環境（組員 D，us-west-2）不使用平台的任何資源，不在本文件範圍。

## 1. 共通規則（草案）

- 平台區域：`us-east-1`。所有資源名稱以 `cloudtube-` 開頭。
- `video_id`：UUID4 去掉連字號的 32 字元小寫字串，由 Web 在建立上傳時產生。
- 時間一律 UTC，格式 ISO 8601，例如 `2026-12-07T08:30:00Z`。
- 段號 `idx` 從 0 開始。寫進檔名時補零到 4 位，例如 `0007`。

## 2. 處理流程與狀態（草案）

| 步驟 | 執行者 | 動作 | 狀態變為 |
|---|---|---|---|
| 1 | Web | `POST /api/uploads` 時建立 DynamoDB 項目，回傳預簽章網址 | `UPLOADING` |
| 2 | 瀏覽器 | 直接 PUT 檔案到 S3 `uploads/{video_id}/source` | |
| 3 | S3 | 上傳完成，事件送到 `cloudtube-split` | |
| 4 | Worker | 收到事件，開始處理 | `SPLITTING` |
| 5 | Worker | 讀片長、產生縮圖、整部轉出聲音音軌、切段（只切影像）並上傳，寫入 `total_chunks`，每段送一則訊息到 `cloudtube-transcode` | `TRANSCODING` |
| 6 | Worker | 轉完一段，上傳結果，把段號加進 `done_chunks` | |
| 7 | Worker | `done_chunks` 的數量等於 `total_chunks` 時，產生各畫質的 `index.m3u8` 與 `master.m3u8` | `READY` |

任一步失敗且已重試到第 3 次時，Worker 把狀態改為 `FAILED`，失敗原因寫進 `error`。網頁看到 `FAILED` 就顯示轉檔失敗，請重新上傳。

`total_chunks` 必須在送出任何分段訊息之前寫入，否則第 7 步的比較會出錯。

## 3. S3（草案）

| Bucket | 路徑 | 寫入者 | 讀取者 |
|---|---|---|---|
| `cloudtube-raw-{account_id}` | `uploads/{video_id}/source` | 瀏覽器（預簽章 PUT） | Worker |
| 同上 | `chunks/{video_id}/{idx:04d}.mp4` | Worker | Worker |
| `cloudtube-hls-{account_id}` | `videos/{video_id}/master.m3u8` | Worker | nginx 快取 |
| 同上 | `videos/{video_id}/{rendition}/index.m3u8` | Worker | nginx 快取 |
| 同上 | `videos/{video_id}/{rendition}/c{idx:04d}.m3u8` | Worker | Worker（串清單） |
| 同上 | `videos/{video_id}/{rendition}/c{idx:04d}_{n:03d}.ts` | Worker | nginx 快取 |
| 同上 | `videos/{video_id}/audio/index.m3u8` | Worker | nginx 快取 |
| 同上 | `videos/{video_id}/audio/a_{n:04d}.ts` | Worker | nginx 快取 |
| 同上 | `videos/{video_id}/thumb.jpg` | Worker | nginx 快取 |
| `cloudtube-artifacts-{account_id}` | `templates/`、`releases/` | 組員 A 的部署腳本 | CloudFormation、EC2 |

- raw bucket：上傳後 7 天由生命週期規則刪除。CORS 允許任何來源的 `PUT`（網址本身有簽章，來源網域部署前不知道）。單檔上限 5 GB。
- hls bucket：不公開。bucket policy 只允許經由 VPC 的 S3 Gateway Endpoint（`aws:SourceVpce`）讀取，也就是只有 VPC 內的 nginx 快取讀得到。存放類別用 Intelligent-Tiering。
- `{rendition}` 只有實際產生的畫質（見第 6 節）。沒有聲音的影片沒有 `audio/`。
- 上傳時要設 Content-Type：`.m3u8` 為 `application/vnd.apple.mpegurl`，`.ts` 為 `video/mp2t`，`.jpg` 為 `image/jpeg`。
- 刪除影片時，Web 刪除 `uploads/{video_id}/`、`chunks/{video_id}/`、`videos/{video_id}/` 三個前綴，再刪 DynamoDB 項目。

## 4. DynamoDB：`cloudtube-videos`（草案）

Partition key 為 `video_id`（S），沒有 sort key 和 GSI。影片列表用 Scan，專題規模下不會有效能問題。計費模式用 on-demand。

| 欄位 | 型別 | 寫入者 | 說明 |
|---|---|---|---|
| `video_id` | S | Web | |
| `title` | S | Web | 1–100 字 |
| `owner_sub` | S | Web | 上傳者的 Cognito `sub`，刪除時比對 |
| `size_bytes` | N | Web | 使用者宣告的檔案大小 |
| `created_at` | S | Web | |
| `status` | S | Web、Worker | 見第 2 節 |
| `duration_sec` | N | Worker | 片長，小數 |
| `total_chunks` | N | Worker | |
| `done_chunks` | NS | Worker | 已完成的段號集合，用 `ADD` 寫入，同一段重做不會重複計算 |
| `views` | N | Web | 用 `ADD views :one` 累加，初始不存在視為 0 |
| `error` | S | Worker | 只在 `FAILED` 時有值 |

轉檔進度為 `len(done_chunks) / total_chunks`。

下列欄位由 Worker 寫入、只給 Worker 自己用，Web 不需要讀，也不要依賴：

| 欄位 | 型別 | 說明 |
|---|---|---|
| `renditions` | L | 實際產生的畫質，例如 `["360p","720p"]` |
| `resolutions` | M | 每種畫質的輸出解析度 |
| `width`、`height` | N | 原片轉正後的解析度 |
| `has_audio` | BOOL | |
| `thumbnail_key`、`hls_master_key` | S | 縮圖、主播放清單的 S3 key（路徑照第 3 節） |
| `split_at`、`ready_at`、`failed_at` | S | 各階段時間，和 `created_at` 一起算端到端轉檔時間 |

Worker 只更新、不建立項目：所有寫入都帶 `attribute_exists(video_id)` 條件，項目不存在（Web 沒建或已刪除）就略過。手動測試時要先建 `UPLOADING` 項目再上傳。

## 5. SQS（草案）

| 佇列 | 可見逾時 | 重試上限 | 失敗後移到 |
|---|---|---|---|
| `cloudtube-split` | 10 分鐘 | 3 次 | `cloudtube-split-dlq` |
| `cloudtube-transcode` | 10 分鐘 | 3 次 | `cloudtube-transcode-dlq` |

DLQ 訊息保留 14 天。

`cloudtube-split` 的訊息是 S3 事件通知原文，由 S3 直接送出。Worker 從 `Records[0].s3.object.key` 解出 `video_id`。S3 建立通知時會送一則 `s3:TestEvent`，收到直接刪除。

`cloudtube-transcode` 的訊息由 Worker 送出，內容為 JSON：

```json
{
  "video_id": "3f2a9c0e8b7d4f1a9c2e5b6d7f8a9b0c",
  "idx": 7,
  "total_chunks": 30,
  "chunk_key": "chunks/3f2a9c0e8b7d4f1a9c2e5b6d7f8a9b0c/0007.mp4"
}
```

Worker 處理任何訊息前先查 DynamoDB，影片已被刪除就直接刪掉訊息。

組員 A 的 Worker 擴展政策以 `cloudtube-transcode` 的 `ApproximateNumberOfMessagesVisible` 除以 Worker ASG 的 `GroupInServiceInstances` 為指標。

## 6. HLS 輸出格式（草案）

| rendition | 短邊 | 影像位元率 |
|---|---|---|
| `360p` | 360 | 800 kbps |
| `720p` | 720 | 2800 kbps |
| `1080p` | 1080 | 5000 kbps |

- 影像 H.264。每個 `.ts` 約 6 秒，各畫質的關鍵影格對齊。
- 聲音是**獨立音軌**：切割時整部一次轉成 AAC 128 kbps、48 kHz 立體聲 HLS（`audio/`），各畫質共用，不跟著分段。
- 以**短邊**判斷畫質：原片短邊低於某畫質就不產生該畫質（不放大），至少產生 `360p`。直拍影片（例如 1080×1920）視為 1080p，`RESOLUTION` 是轉正後的寬×高（例如 `1080x1920`）。
- 切段約 120 秒一段（`CHUNK_SECONDS`），只切影像、用 `-c copy` 並保留原始時間戳，實際長度會因關鍵影格位置而略有不同。
- `index.m3u8` 依段號串接各段的 `c{idx:04d}.m3u8`，段與段之間**不加** `#EXT-X-DISCONTINUITY`（時間戳本來就連續；獨立音軌不分段，也不能加），結尾有 `#EXT-X-ENDLIST`。
- `master.m3u8`：有聲音時用 `#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="aud"` 宣告音軌，每個 `#EXT-X-STREAM-INF` 帶 `AUDIO="aud"`，`#EXT-X-VERSION:4`。依序列出**實際產生的**畫質，每項帶 `BANDWIDTH`（含聲音）與 `RESOLUTION`。
- 播放器的畫質選單依 `master.m3u8` 的內容動態產生（hls.js 的 `hls.levels`），不要寫死三個。

## 7. CloudFormation 輸出與環境變數（草案）

組員 A 的範本輸出下列值，EC2 開機時寫進 `/etc/cloudtube.env`。Web 與 Worker 只從環境變數讀設定，程式裡不寫死任何資源名稱。本機開發時從 `.env` 讀。

| Stack 輸出 | 環境變數 | Web | Worker |
|---|---|---|---|
| | `AWS_REGION` | ✓ | ✓ |
| `RawBucketName` | `RAW_BUCKET` | ✓ | ✓ |
| `HlsBucketName` | `HLS_BUCKET` | ✓ | ✓ |
| `VideosTableName` | `VIDEOS_TABLE` | ✓ | ✓ |
| `SplitQueueUrl` | `SPLIT_QUEUE_URL` | | ✓ |
| `TranscodeQueueUrl` | `TRANSCODE_QUEUE_URL` | | ✓ |
| `UserPoolId` | `COGNITO_USER_POOL_ID` | ✓ | |
| `UserPoolClientId` | `COGNITO_CLIENT_ID` | ✓ | |
| `CognitoDomain` | `COGNITO_DOMAIN` | ✓ | |
| `AppBaseUrl` | `APP_BASE_URL` | ✓ | |
| | `FLASK_SECRET_KEY` | ✓ | |
| | `CHUNK_SECONDS`（預設 120） | | ✓ |
| | `TMP_ROOT`（`/var/tmp/cloudtube`） | | ✓ |
| | `AUTH_DISABLED`（僅本機設為 1） | ✓ | |

`APP_BASE_URL` 是使用者連進來的網址（ALB 網域），Cognito 登入完成後導回這裡。值為 `https://{ALB 網域}`。Cognito 規定 callback 網址必須用 HTTPS，只有 `localhost`、`127.0.0.1`、`[::1]` 可以用 http，而且僅限測試。ALB 沒有正式網域，因此掛自簽憑證，瀏覽器第一次連線會顯示憑證警告。本機開發用 `http://localhost:8000` 不受影響。

`FLASK_SECRET_KEY` 不進 git，以 `NoEcho` 的 stack 參數傳入。第一次部署時由部署腳本產生隨機值，之後的部署沿用同一個值，已登入的使用者不會因為重新部署而被登出。

其他 A 與 B、C 之間的約定：

- 每台 Web EC2 上跑 nginx（監聽 80）與 Flask（監聽 `127.0.0.1:8000`），ALB Target Group 連到 80。nginx 不另外獨立成一層機器。
- nginx 把 `/videos/` 開頭的請求經 S3 Gateway Endpoint 轉給 hls bucket 並快取，其他請求轉給 Flask。nginx 設定由 A 負責，D 做實驗的 nginx 設定可以共用。
- 健康檢查路徑為 `/healthz`，經 nginx 轉給 Flask，回 200 即健康。
- EC2 上程式碼放在 `/opt/cloudtube`，以 systemd 服務 `cloudtube-web`、`cloudtube-worker` 啟動。
- Web 在 `web/app.py` 提供 Flask 物件 `app`，由 gunicorn 以 `web.app:app` 啟動。
- Worker 在 `worker/__main__.py` 提供進入點，以 `python -m worker` 啟動。
- 兩個服務以系統使用者 `cloudtube` 執行，不用 root。程式不能寫入 `/opt/cloudtube`，轉檔等暫存檔寫到 `/var/tmp`（Worker 的 `TMP_ROOT` 設為 `/var/tmp/cloudtube`，目錄擁有者為 `cloudtube`）。Amazon Linux 2023 的 `/tmp` 是記憶體（tmpfs，c5.large 約 1.9 GB），放不下大影片的原始檔加分段（約原始檔的 2 倍）。

## 8. Web API（草案）

頁面：

| 路徑 | 需登入 | 說明 |
|---|---|---|
| `GET /` | 否 | 影片列表 |
| `GET /upload` | 是 | 上傳與轉檔進度 |
| `GET /watch/{video_id}` | 否 | 播放 |
| `GET /login`、`GET /auth/callback`、`GET /logout` | | Cognito Hosted UI 登入流程 |
| `GET /healthz` | 否 | 健康檢查，不呼叫任何 AWS 服務 |

JSON API 失敗時一律回 `{"error": "說明"}` 與對應的 HTTP 狀態碼（400、401、403、404）。

**`POST /api/uploads`**（需登入）

```jsonc
// request
{"title": "社團成發 2026", "size_bytes": 1048576000}
// response 201
{"video_id": "3f2a...", "upload_url": "https://cloudtube-raw-...s3.amazonaws.com/uploads/3f2a.../source?X-Amz-..."}
```

`size_bytes` 超過 5 GB 回 400。

**`GET /api/videos`**：只回 `READY` 的影片，依 `created_at` 由新到舊。

```json
{
  "videos": [
    {
      "video_id": "3f2a...",
      "title": "社團成發 2026",
      "duration_sec": 3612.4,
      "views": 42,
      "created_at": "2026-12-07T08:30:00Z",
      "thumbnail_url": "/videos/3f2a.../thumb.jpg",
      "playlist_url": "/videos/3f2a.../master.m3u8"
    }
  ]
}
```

**`GET /api/videos/{video_id}`**：上傳頁每 2 秒輪詢一次。

```json
{"video_id": "3f2a...", "status": "TRANSCODING", "done": 8, "total": 10, "error": null}
```

`SPLITTING` 之前 `total` 為 null。

**`POST /api/videos/{video_id}/view`**：播放頁開始播放時呼叫一次，回 204。

**`DELETE /api/videos/{video_id}`**（需登入）：只有 `owner_sub` 相同的使用者可以刪除，否則回 403。成功回 204。

縮圖與播放網址和網站同一個來源，一律用 `/videos/...` 開頭的相對路徑，由後端組好，前端不自己拼。

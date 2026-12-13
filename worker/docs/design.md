# CloudTube — 組員 C 轉檔子系統設計

> 負責範圍：切割、分段轉檔、SQS、DLQ、完成計數、播放清單、縮圖、Worker ASG 自動擴展、CloudWatch 儀表板；後期支援實驗一的結果與圖表整理。
> 報告題目：**分段平行轉檔、自動擴展**。
> 依據：《CloudTube — 期末專題提案》第 3.2、4.2、4.4、4.5、5.2、6 節。
> **介面以 [`docs/contracts.md`](../../docs/contracts.md) 為準**（S3 路徑、DynamoDB 欄位、SQS 訊息、環境變數）；本文件和約定不一致時，以約定為準。和提案不同的決定見 [`docs/decisions.md`](../../docs/decisions.md)（D1 LabInstanceProfile、D2 以自建 nginx 快取取代 CloudFront）。

---

## 0. 一頁總覽

```
瀏覽器 ──預簽章 PUT──▶ S3 uploads/{video_id}/source
                          │ ObjectCreated 事件
                          ▼
                   SQS  cloudtube-split ──(3 次失敗)──▶ split-dlq
                          │
             ┌────────────┴─────────── Worker（同一隻程式、同一個 ASG）──────────────┐
             │ ① 切割任務：ffprobe → 縮圖 → ffmpeg -c copy 切 N 段 → 寫 total=N → 送 N 則  │
             │ ② 分段任務：下載第 i 段 → 一次解碼、輸出 3 種畫質 HLS → 上傳 → 完成數 +1        │
             │ ③ 收尾：完成數 == N 的那台 → 串接播放清單 → master.m3u8 → status=READY       │
             └──────────────────────────────────────────────────────────────────────┘
                          ▲
                   SQS  cloudtube-transcode ──(3 次失敗)──▶ transcode-dlq
                          │
CloudWatch：transcode 排隊數 ÷ Worker 台數 ──目標追蹤──▶ Worker ASG 1~6 台
```

C 產出的東西：

| 產出 | 放在 repo 哪裡 | 交給誰 |
|---|---|---|
| Worker 程式（切割、轉檔、收尾、DLQ 清掃、指標） | `worker/` | A 打包進 Worker AMI |
| systemd 服務檔、user-data 片段 | `worker/deploy/` | A 放進 Launch Template |
| SQS、DLQ、S3 事件通知、Worker ASG 擴展政策、儀表板、警報的 CloudFormation 片段 | `infra/worker.yaml` | A 合併進主範本 |
| DynamoDB 欄位約定、S3 路徑約定 | 本文件第 2 節 | B（網頁、進度、刪除） |
| 實驗一分析腳本與圖表 | `analysis/exp1/` | D 提供原始資料 |

**已驗證**（本機 ffmpeg 6.1 + Chromium + hls.js 1.x）：150 秒 1080p 影片切 4 段、平行轉 3 種畫質、只串接播放清單後，hls.js 從頭播到尾（150.17 秒），並自動從 360p 切到 720p 再到 1080p。本機管線在 `worker/local_pipeline.py`。

---

## 1. 處理流程與狀態機

### 1.1 影片狀態（DynamoDB `status`）

```
UPLOADING ──(S3 事件、Worker 收到切割任務)──▶ SPLITTING ──(寫入 total_chunks)──▶ TRANSCODING
   (B 發預簽章網址時寫入)                                                      │
                                                    done_chunks 數量 == total_chunks
                                                                               ▼
                       FAILED ◀──(任何任務第 3 次失敗 / 進 DLQ)──        FINALIZING ──▶ READY
```

- `UPLOADING` 由 B 寫入；其他狀態都由 Worker 寫入。
- 網頁進度條：`len(done_chunks) / total_chunks`，例如「已完成 8／10 段」。
- `FAILED` 時網頁顯示「轉檔失敗，請重新上傳」，附 `error`。

### 1.2 為什麼只有一種 Worker

提案 4.2 說「同一群 Worker 也負責切割影片」。切割用 `-c copy`，60 分鐘影片只需幾秒到幾十秒（大部分時間花在從 S3 下載），不值得另開一個 ASG。同一支程式輪流拉兩個佇列，**切割佇列優先**，讓新影片盡快拆成分段，分散給所有 Worker。

---

## 2. 資料約定（要和 B 對齊的部分）

### 2.1 S3 路徑

| 用途 | Bucket | Key | 寫入者 | 生命週期 |
|---|---|---|---|---|
| 原始影片 | raw | `uploads/{video_id}/source`（沒有副檔名） | 瀏覽器（B 的預簽章網址） | B 刪影片時一起刪 |
| 中繼分段 | raw | `chunks/{video_id}/{i:04d}.mp4` | Worker | 1 天後刪除 |
| 每段播放清單 | hls | `videos/{video_id}/{rend}/c{i:04d}.m3u8` | Worker | 同下 |
| HLS 片段 | hls | `videos/{video_id}/{rend}/c{i:04d}_{k:03d}.ts` | Worker | Intelligent-Tiering |
| 畫質播放清單 | hls | `videos/{video_id}/{rend}/index.m3u8` | Worker（收尾） | 同上 |
| 主播放清單 | hls | `videos/{video_id}/master.m3u8` | Worker（收尾） | 同上 |
| 聲音（獨立音軌） | hls | `videos/{video_id}/audio/index.m3u8`、`audio/a_{k:04d}.ts` | Worker（切割） | 同上 |
| 縮圖 | hls | `videos/{video_id}/thumb.jpg` | Worker（切割） | 同上 |

- `{rend}` ∈ `360p`、`720p`、`1080p`。
- **輸出檔名固定**（提案 4.4）：同一段重做只會覆蓋，不會產生重複檔案。
- 刪除影片時，B 刪 `uploads/{video_id}/`、`chunks/{video_id}/`、`videos/{video_id}/` 三個前綴，再刪 DynamoDB 項目。
- 上傳 Content-Type：`.m3u8` → `application/vnd.apple.mpegurl`，`.ts` → `video/mp2t`，`.jpg` → `image/jpeg`。
- 提醒 B：單一預簽章 PUT 最多 5 GB。提案上限也是 5 GB，剛好卡在邊界；要更大就得改用 multipart 預簽章。

### 2.2 DynamoDB（表格由 B 建立；C 寫入以下欄位）

| 欄位 | 型別 | 寫入時機 | 說明 |
|---|---|---|---|
| `video_id` | S（PK） | B | 32 字元小寫 uuid4 hex |
| `title`、`owner_sub`、`size_bytes`、`created_at`、`views` | | B | Worker 不動 |
| `status` | S | 見 1.1 | B 建立時 `UPLOADING`；Worker 只更新、**不建立項目** |
| `duration_sec` | N | 切割 | 影片長度，首頁顯示 |
| `width`、`height` | N | 切割 | 原始解析度 |
| `renditions` | L | 切割 | 例如 `["360p","720p","1080p"]`，高於原始解析度的畫質不做（Worker 內部用，C 提議寫進約定） |
| `resolutions`、`has_audio` | M、BOOL | 切割 | 收尾寫 master.m3u8 用（Worker 內部） |
| `thumbnail_key` | S | 切割 | |
| `total_chunks` | N | 切割（**先寫入，才送分段任務**） | |
| `done_chunks` | NS | 每段完成 | 已完成段號的集合（見 2.3） |
| `hls_master_key` | S | 收尾 | Web 回傳 `/videos/...` 相對網址給播放器（經 nginx） |
| `split_at`、`ready_at`、`failed_at` | S（ISO 8601 UTC） | 各階段 | 和 B 寫的 `created_at` 一起算端到端轉檔時間 |
| `error` | S | 失敗 | |

### 2.3 完成計數：用「集合」而不是 `+1`

SQS 標準佇列保證**至少一次**送達：同一段可能被處理兩次（例如 Worker 做完、還沒刪訊息就掛了）。如果用 `ADD completed :1`，同一段重做就會被算兩次，造成「10 段只完成 9 段就以為做完」。

改法：把**段號**加進數字集合，集合天生去重。

```python
resp = table.update_item(
    Key={"video_id": vid},
    UpdateExpression="ADD done_chunks :i",
    ExpressionAttributeValues={":i": {idx}},  # boto3 的 Table 資源：Python set → NS
    ReturnValues="ALL_NEW",
)
item = resp["Item"]
if len(item["done_chunks"]) == int(item["total_chunks"]) and item["status"] != "READY":
    finalize(vid, item)  # 冪等：重跑只會覆蓋同樣的檔案
```

- 多台 Worker 同時回報也不會算錯：DynamoDB 單一項目的 `UpdateItem` 是原子操作。
- **誰來收尾**：看到集合滿了、狀態又還不是 READY 的那台就收尾。收尾只是讀 N 份小播放清單、寫 3+1 份檔案，結果固定，所以就算兩台都做也無害。不用條件鎖，也就不會發生「搶到鎖的那台掛掉、影片永遠卡在 FINALIZING」。
- 60 分鐘影片只有 30 段，集合大小遠低於 400 KB 的項目上限。

### 2.4 SQS 訊息格式

**切割佇列**：直接接收 S3 事件通知（不經過 Web）。

```json
{"Records":[{"eventName":"ObjectCreated:Put","s3":{"bucket":{"name":"..."},"object":{"key":"uploads/3f2a.../source","size":123}}}]}
```

兩個陷阱：
1. `object.key` 經過 URL 編碼，要先 `urllib.parse.unquote_plus()` 再用。
2. 設定通知時，S3 會先送一則 `{"Event":"s3:TestEvent"}`，要直接刪掉。

**分段佇列**：由切割步驟送出，每段一則。

```json
{"video_id":"3f2a...","idx":3,"total_chunks":10,"chunk_key":"chunks/3f2a.../0003.mp4"}
```

`start` 來自切割時 `-segment_list_type csv` 輸出的實際起點。用 `-c copy` 切只能切在關鍵影格，每段不會剛好 120 秒，所以要用實際值。

---

## 3. Worker 程式設計

### 3.1 檔案結構

```
worker/
├── __main__.py        # 進入點：python -m worker（contracts.md 第 7 節）
├── worker_main.py     # 主迴圈：拉佇列（切割優先）、心跳、縮減保護、成功才刪訊息
├── split.py           # 切割任務：讀影片資訊、縮圖、切 N 段、送 N 則分段任務
├── transcode.py       # 分段任務：一次解碼輸出多種畫質 HLS、完成計數
├── finalize.py        # 收尾：串接播放清單、master.m3u8、READY
├── playlist.py        # 播放清單合併（純函式）
├── ffmpeg_cmd.py      # ffmpeg / ffprobe 指令組裝（純函式）
├── common.py          # AWS 用戶端、S3 路徑約定、狀態、S3 事件解析、mark_failed
├── dlq_sweeper.py     # 背景執行緒：把 DLQ 裡的影片標記 FAILED
├── metrics.py         # CloudWatch 指標（每 30 秒批次送出）
├── config.py          # 從環境變數讀設定
├── local_pipeline.py  # 不用 AWS，在本機跑一次完整轉檔（同一套 ffmpeg 指令）
├── deploy/cloudtube-worker.service
├── dev/               # 自己的 Lab 建 / 刪開發用資源（dev-setup.sh、dev-teardown.sh）
├── tools/player.html  # hls.js 測試播放器
├── docs/design.md     # 本文件
└── tests/             # 單元測試 + moto 端到端測試（pytest）
```

### 3.2 主迴圈

```python
def main():
    start_dlq_sweeper_thread()
    while True:
        msg, queue = receive(SPLIT_Q, wait=1) or receive(CHUNK_Q, wait=19)  # 切割優先
        if not msg:
            continue
        hb = Heartbeat(queue, msg["ReceiptHandle"], every=60, extend_to=300)  # 背景延長可見逾時
        try:
            set_scale_in_protection(True)
            handle_split(msg) if queue == SPLIT_Q else handle_chunk(msg)
            sqs.delete_message(QueueUrl=queue, ReceiptHandle=msg["ReceiptHandle"])
        except Exception as e:
            log.exception("task failed")
            metrics.put("TaskFailures", 1, queue=name(queue))
            if int(msg["Attributes"]["ApproximateReceiveCount"]) >= MAX_RECEIVE:  # 第 3 次
                mark_failed(video_id_of(msg), str(e)[:500])
            # 不刪訊息；把可見逾時縮成 30 秒，讓別台快點重試，不必等 10 分鐘
            sqs.change_message_visibility(QueueUrl=queue, ReceiptHandle=..., VisibilityTimeout=30)
        finally:
            hb.stop()
            set_scale_in_protection(False)
            cleanup_tmp()
```

重點：

| 設計 | 原因 |
|---|---|
| `MaxNumberOfMessages=1` | c5.large 只有 2 vCPU，ffmpeg 一次就會吃滿；一台一次做一段，排隊數 ÷ 台數才準 |
| 長輪詢（`WaitTimeSeconds` 最多 20） | 佇列空時不會一直打 API |
| 可見逾時 10 分鐘 + 每 60 秒心跳延長 | 提案定 10 分鐘（大於一段的轉檔時間）。心跳是保險：轉得比預期慢時，訊息不會被別台重複領走 |
| 失敗不刪訊息、可見逾時改 30 秒 | 交給 SQS 重試；第 3 次失敗後由 redrive 移到 DLQ |
| 處理中開啟縮減保護（scale-in protection） | 縮減時 ASG 不會關掉正在轉檔的機器（見 5.4） |
| 暫存放 `TMP_ROOT`（預設 `/tmp/cloudtube`，照約定），每個任務一個子資料夾，結束就刪 | 磁碟不會塞滿；AL2023 的 `/tmp` 是記憶體，見 contract-proposals P7 |
| systemd `Restart=always` | 程式崩潰會自動重啟；訊息會在可見逾時後回到佇列 |

### 3.3 切割任務（`split.py`）

1. 解析 S3 事件 → `video_id`，`UpdateItem status=SPLITTING, split_at=now`。
2. `boto3 download_file` 下載原始檔（走 S3 Gateway Endpoint，不經 NAT）。
3. `ffprobe` 取得長度、寬高、是否有音訊。**讀不出來就丟例外**，這個壞檔會重試 3 次後進 DLQ，網頁顯示「轉檔失敗」，正好用來 demo DLQ。
4. 縮圖：取 `min(10 秒, 長度 × 10%)` 那一格，寬 640。上傳 `videos/{vid}/thumb.jpg`。
5. **聲音整部一次轉**成獨立音軌（有聲音才做），上傳到 `videos/{vid}/audio/`：
   ```bash
   ffmpeg -copyts -i source -map 0:a:0 -vn -c:a aac -b:a 128k -ac 2 -ar 48000 \
     -f hls -hls_time 6 -hls_playlist_type vod -hls_segment_filename audio/a_%04d.ts audio/index.m3u8
   ```
   聲音編碼很快（100 秒的聲音約 2.5 秒），放在切割步驟不會拖慢流程。為什麼不跟著影像切段，見 3.6。
6. 切割**影像**（不重新編碼、**保留原始時間戳**）：
   ```bash
   ffmpeg -i source -map 0:v:0 -c copy \
     -f segment -segment_time $CHUNK_SECONDS \
     -segment_list chunks.csv -segment_list_type csv %04d.mp4
   ```
   - **不加 `-reset_timestamps`**：每段保留它在整部影片裡的原始時間戳，轉檔時用 `-copyts` 原樣沿用。
   - 分段容器用 `.mkv`：不管原始檔是 mp4、mov 還是 webm，mkv 幾乎都能直接 copy。
   - `CHUNK_SECONDS` 預設 120（提案「每段約 2 分鐘」）。**demo 時建議改成 30**：demo 用的短影片才切得出夠多段，畫面上看得到 6 台 Worker 同時在轉。
7. 上傳所有分段到 `chunks/{vid}/`。
8. **先**寫 `total_chunks=N, renditions=..., duration_sec, thumbnail_key, status=TRANSCODING`，**再**用 `send_message_batch`（每批 10 則）送出 N 則分段任務。順序不能反：如果先送任務，第一段可能在 `total_chunks` 寫入前就轉完，完成判斷會出錯。
9. 切割任務重做時，可能把某些分段任務送兩次。這不影響結果：輸出檔名固定，完成計數又用集合去重。

### 3.4 分段任務（`transcode.py`）：只轉影像，一次解碼、同時輸出三種畫質

一段只解碼一次，用 `split` 濾鏡分成三路，各自縮放、編碼成 HLS（只有影像，聲音在切割時已經轉好）。已在本機與 Lab 驗證：

```bash
ffmpeg -copyts -i 0003.mp4 -filter_complex \
  "[0:v]split=3[s0][s1][s2];[s0]scale=…360…,format=yuv420p[v0];[s1]scale=…720…,format=yuv420p[v1];[s2]scale=…1080…,format=yuv420p[v2]" \
  -map "[v0]" -an -c:v libx264 -preset veryfast -profile:v high -level:v 3.0 -b:v 800k -maxrate 856k -bufsize 1200k \
     -force_key_frames "expr:gte(t,n_forced*6)*lt(t,{段長-2})" -sc_threshold 0 \
     -f hls -hls_time 6 -hls_playlist_type vod -hls_segment_filename "360p/c0003_%03d.ts" 360p/c0003.m3u8 \
  -map "[v1]" ...（同上，720p 2800k）... 720p/c0003.m3u8 \
  -map "[v2]" ...（同上，1080p 5000k）... 1080p/c0003.m3u8
```
（`scale` 實際寫法是「短邊縮到 360/720/1080」，直拍影片也適用；`format=yuv420p` 把 iPhone 的 10-bit 轉成瀏覽器播得動的 8-bit。）

| 參數 | 為什麼 |
|---|---|
| `-force_key_frames "expr:gte(t,n_forced*6)"` + `-sc_threshold 0` | 三種畫質每 6 秒都有一個關鍵影格，切在同樣的位置，hls.js 才能在片段邊界無縫切換畫質 |
| `-hls_time 6` | 每個 `.ts` 約 6 秒，和實驗設定一致 |
| `-copyts` | 沿用切割時保留的原始時間戳，各段在時間軸上首尾相接（見 3.6） |
| `*lt(t,{段長-2})` | 每段最後 2 秒內不再強制關鍵影格，零頭併進前一個片段，不會在每段結尾多出 0.x 秒的小片段 |
| `-an` | 分段只有影像；聲音是獨立音軌 |
| `-preset veryfast` | c5.large 上速度和畫質的折衷；要更快就改 `superfast` |
| `-maxrate` / `-bufsize` | 限制位元率峰值，`BANDWIDTH` 才可信 |
| 畫質階梯 | 360p 800k、720p 2800k、1080p 5000k；**高於原始解析度的不做**（720p 的影片就只做 360p、720p） |

做完：上傳 `.ts` 到 `videos/{vid}/{rend}/`，上傳每段播放清單 `c{i:04d}.m3u8` 到同一個資料夾，執行 2.3 的 `ADD done_chunks`，送出指標 `ChunkTranscodeSeconds`。

### 3.5 收尾（`finalize.py`）：合併只串接清單、不重新編碼

每種畫質：
1. 依段號讀 N 份 `c{i:04d}.m3u8`（hls 桶）。
2. 依序串接 `#EXTINF` 與片段檔名（**不加 `#EXT-X-DISCONTINUITY`**，時間戳本來就連續）。
3. `#EXT-X-TARGETDURATION` = 所有 `EXTINF` 的最大值無條件進位；加上 `#EXT-X-PLAYLIST-TYPE:VOD` 和 `#EXT-X-ENDLIST`。
4. 寫入 `videos/{vid}/{rend}/index.m3u8`。

接著寫 `master.m3u8`：有聲音時先宣告獨立音軌，每種畫質都引用它：
```
#EXTM3U
#EXT-X-VERSION:4
#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="aud",NAME="audio",DEFAULT=YES,AUTOSELECT=YES,URI="audio/index.m3u8"
#EXT-X-STREAM-INF:BANDWIDTH=3200000,RESOLUTION=1280x720,CODECS="avc1.64001f,mp4a.40.2",AUDIO="aud"
720p/index.m3u8
…
```
最後 `status=READY, hls_master_key, ready_at`，並送出 `VideoEndToEndSeconds = ready_at − created_at`（created_at 由 B 建立項目時寫入）。

播放清單只在收尾時寫一次（VOD），之後不會變，所以 nginx 快取（D2）可以放心快取。

### 3.6 段落交界怎麼做到無縫（12/3 Lab 實測發現「交界會頓一下」後的改進）

**第一版做法**：每段連同聲音一起轉，切割時 `-reset_timestamps` 讓每段從 0 開始，轉檔時用 `-output_ts_offset` 加回起點，播放清單在段與段之間加 `#EXT-X-DISCONTINUITY`。播放時交界處會頓一下，量測後找到兩個原因：

| 問題 | 量測結果 | 原因 |
|---|---|---|
| 聲音有空隙 | 每個交界約 **50 毫秒**沒有聲音（前段聲音結束在 29.994 秒，下段 30.046 秒才開始） | 每段各自編碼 AAC，開頭有編碼器預熱；切點落在影像關鍵影格，不在聲音的音框邊界上 |
| 影像差一兩格 | 交界處不是空 1 格、就是重疊 1～2 格 | 重設時間戳再加偏移量，捨入誤差累積在交界處 |

hls.js 會在空隙塞靜音、硬把時間軸對齊，所以不會整個卡住，但聽起來、看起來就是「頓一下」。

**改進後**（業界常見的分段轉檔做法）：

1. **聲音不切段**：切割時整部影片的聲音一次轉成獨立音軌。聲音沒有交界，自然不會有空隙。
2. **保留原始時間戳**：切割不加 `-reset_timestamps`，轉檔加 `-copyts`。每一格影像都落在它在整部影片時間軸上的原位。
3. **播放清單不加 `DISCONTINUITY`**：時間戳已經連續，對播放器來說就是一條連續的串流。HLS 規範也要求獨立音軌與影像的 `DISCONTINUITY` 位置一致，聲音不切段就不能加。

**驗證**：100 秒 1080p、30fps、有 B-frame 的影片切 4 段。
- 每個交界的下一段第一格剛好比上一段最後一格晚一格（PTS、DTS 都是 1/30 秒）。
- 總影格數 3000，和原始影片相同。
- hls.js 的影像緩衝區正好是 0.067～100.067 秒（等於原始影片），跨三個交界都沒有卡頓事件。
- 自動化測試 `assert_continuous` 會在每次測試時檢查這件事。

> 這段可以直接做成投影片：「為什麼分段轉檔的交界會頓一下、怎麼量出來、怎麼修」。

### 3.6 DLQ 處理（`dlq_sweeper.py`）

失敗有兩種情況：
- **程式丟例外**：主迴圈看到 `ApproximateReceiveCount >= 3`，在訊息進 DLQ 之前就標記 `FAILED`。
- **Worker 整台掛掉或卡住**：沒有程式能標記，訊息逾時 3 次後被 SQS 移到 DLQ。

所以每台 Worker 另開一條背景執行緒，每 60 秒對兩個 DLQ 各收一次訊息：解析出 `video_id`、標記 `FAILED`，然後**不刪訊息**，把可見逾時設成 12 小時。這樣：
- 不用另外寫 Lambda，Learner Lab 裡少一個要管的元件；
- DLQ 的訊息數維持大於 0，儀表板和警報看得到；
- DLQ 保留期設 14 天，事後可以拿訊息內容除錯。

`mark_failed` 加條件 `status <> READY`，避免把已經成功的影片標成失敗。

---

## 4. SQS 與 DLQ 設定

| 佇列 | 可見逾時 | 長輪詢 | 保留期 | Redrive |
|---|---|---|---|---|
| `cloudtube-split` | 600 秒 | 20 秒 | 4 天 | `maxReceiveCount: 3` → `cloudtube-split-dlq` |
| `cloudtube-transcode` | 600 秒 | 20 秒 | 4 天 | `maxReceiveCount: 3` → `cloudtube-transcode-dlq` |
| `cloudtube-split-dlq`、`cloudtube-transcode-dlq` | 30 秒 | — | 14 天 | — |

```yaml
# infra/worker.yaml（片段）
TranscodeDLQ:
  Type: AWS::SQS::Queue
  Properties: { QueueName: !Sub "cloudtube-transcode-dlq", MessageRetentionPeriod: 1209600 }
TranscodeQueue:
  Type: AWS::SQS::Queue
  Properties:
    QueueName: !Sub "cloudtube-transcode"
    VisibilityTimeout: 600
    ReceiveMessageWaitTimeSeconds: 20
    RedrivePolicy: { deadLetterTargetArn: !GetAtt TranscodeDLQ.Arn, maxReceiveCount: 3 }
# SplitQueue / SplitDLQ 同上

SplitQueuePolicy:                     # 允許 S3 把事件送進切割佇列
  Type: AWS::SQS::QueuePolicy
  Properties:
    Queues: [!Ref SplitQueue]
    PolicyDocument:
      Statement:
        - Effect: Allow
          Principal: { Service: s3.amazonaws.com }
          Action: sqs:SendMessage
          Resource: !GetAtt SplitQueue.Arn
          Condition:
            ArnLike: { aws:SourceArn: !Sub "arn:aws:s3:::${AWS::StackName}-raw-${AWS::AccountId}" }
```

S3 事件通知設在 raw bucket（A 的範本），條件是 `s3:ObjectCreated:*`、前綴 `uploads/`。

> **給 A 的 CloudFormation 陷阱**：bucket 的 `NotificationConfiguration` 依賴佇列政策，佇列政策又要知道 bucket ARN，會形成循環相依。解法是 bucket 用**固定命名** `!Sub "${AWS::StackName}-raw-${AWS::AccountId}"`，佇列政策直接拼出 ARN，不要 `!Ref` bucket，並讓 bucket `DependsOn: SplitQueuePolicy`。

---

## 5. Worker ASG 自動擴展

### 5.1 指標：每台平均分到的排隊數

```
BacklogPerWorker = transcode 佇列可見訊息數 ÷ InService Worker 台數
```

依 contracts.md 第 5 節只看 transcode 佇列：切割幾秒就做完，而且最少一直有 1 台在接；切割完成後才會產生大量分段任務，這才是需要加機器的時候。

這是 AWS 文件建議的 SQS 擴展做法。CPU 不準：轉檔時 CPU 永遠接近 100%，看不出排了多少工作。

### 5.2 目標值怎麼定

- **實測（12/3，c5.large，真實影片 1920×1080 16:9、片長 3:18，取前 2 分鐘 → 三種畫質，preset veryfast）：206 秒**，約 1.7 倍片長；user 410 秒 ÷ real 206 秒 ≈ 2.0，兩顆 vCPU 全滿，證實一台一次只做一段是對的。
  - 可見逾時 600 秒是一段轉檔時間的 2.9 倍，夠用（另有心跳保險）。
  - 60 分鐘影片 30 段：1 台約 30 × 206 秒 ≈ 103 分鐘；6 台 5 輪 ≈ 17 分鐘（加切割、收尾約 18～19 分鐘）。
  - demo 用 `CHUNK_SECONDS=30`：一段約 52 秒，擴展效果在幾分鐘內看得到。
- **Lab 端到端實測（12/3，1 台 c5.large，`CHUNK_SECONDS=30`）**：197.7 秒影片切成 7 段（切割 1.6 秒）；完整的 30 秒段每段 50～56 秒（平均約 53 秒），最後一段 18 秒花 29 秒；收尾 0.4 秒；從開始切割到 READY 共 **6 分鐘**。段落完成順序是 2、0、6、1、3、4、5（SQS 標準佇列不保證順序），集合計數照樣正確。
- 希望新排進來的一段最多等約 2 輪就輪到它 → **目標值 = 2**。
- 例：60 分鐘影片 = 30 段，30 ÷ 2 = 15 台 → 被上限 6 台截住，6 台全開。
- 最少 1 台（隨時有人接切割任務），最多 6 台（提案）。

### 5.3 CloudFormation：目標追蹤 + 指標運算

> 12/13 更新：正式版由 A 依 SPEC ASG-04 寫進 `compute.yaml`（指標運算為 `m1 / m2`）；C 的可部署版本在 [`../dev/autoscale-dev.yaml`](../dev/autoscale-dev.yaml)，實測步驟見 [`autoscaling-guide.md`](autoscaling-guide.md)，交接見 [`infra-handoff.md`](infra-handoff.md)。下面是第 1 週的草稿。

```yaml
WorkerASG:
  Type: AWS::AutoScaling::AutoScalingGroup
  Properties:
    MinSize: 1
    MaxSize: 6
    VPCZoneIdentifier: [!Ref PrivateSubnetA, !Ref PrivateSubnetB]   # 跨兩個 AZ
    LaunchTemplate: { LaunchTemplateId: !Ref WorkerLT, Version: !GetAtt WorkerLT.LatestVersionNumber }
    MetricsCollection:                    # ⚠ 一定要開，否則沒有 GroupInServiceInstances 指標
      - Granularity: 1Minute

WorkerScaling:
  Type: AWS::AutoScaling::ScalingPolicy
  Properties:
    AutoScalingGroupName: !Ref WorkerASG
    PolicyType: TargetTrackingScaling
    EstimatedInstanceWarmup: 90           # AMI 已預裝 ffmpeg 和程式碼，開機即可接工作
    TargetTrackingConfiguration:
      TargetValue: 2
      CustomizedMetricSpecification:
        Metrics:
          - Id: transcode
            ReturnData: false
            MetricStat:
              Stat: Sum
              Metric:
                Namespace: AWS/SQS
                MetricName: ApproximateNumberOfMessagesVisible
                Dimensions: [{ Name: QueueName, Value: !GetAtt TranscodeQueue.QueueName }]
          - Id: workers
            ReturnData: false
            MetricStat:
              Stat: Average
              Metric:
                Namespace: AWS/AutoScaling
                MetricName: GroupInServiceInstances
                Dimensions: [{ Name: AutoScalingGroupName, Value: !Ref WorkerASG }]
          - Id: backlog_per_worker
            Label: BacklogPerWorker
            Expression: "IF(workers > 0, transcode / workers, transcode)"
            ReturnData: true
```

### 5.4 縮減時不要殺掉正在轉檔的機器

目標追蹤只看「可見」訊息數。所有工作都被領走、正在轉的時候，排隊數會掉到 0，ASG 可能開始縮減，把正在轉檔的機器關掉。雖然訊息會在逾時後回到佇列由別台重做（結果正確），但會浪費好幾分鐘。

解法：Worker 領到任務時呼叫 `autoscaling.set_instance_protection(ProtectedFromScaleIn=True)`，做完改回 `False`。ASG 縮減時只會挑沒有保護的閒置機器。

> 需要確認 Learner Lab 的 `LabRole` 能不能呼叫這支 API（第 2 週第一件事）。如果不行，退而求其次：縮減冷卻時間拉長到 300 秒，加上可見逾時與心跳兜底。

### 5.5 反應速度與 demo 注意事項

- SQS 指標每分鐘一筆；目標追蹤的擴展警報要連續 3 筆超標才觸發，所以**從上傳到開始加機器約 3～5 分鐘**。縮減警報要連續 15 分鐘低於目標，比較保守。
- 佇列閒置超過 6 小時，SQS 會暫停送指標，恢復時可能延遲最多 15 分鐘。**demo 前 30 分鐘先上傳一部小影片「暖身」**。
- 想讓 demo 反應更快：另外加一個**步進擴展**政策（1 筆資料點就觸發，`BacklogPerWorker > 2` 加 2 台、`> 4` 加 4 台），和目標追蹤並存。
- demo 影片建議：一次上傳 3～5 部各 5 分鐘的影片，`CHUNK_SECONDS=30` → 50 段以上，儀表板上看得到排隊數衝高、Worker 從 1 台加到 6 台、排隊數下降，最後縮回 1 台。

---

## 6. CloudWatch 指標、儀表板與警報

### 6.1 Worker 送出的自訂指標（命名空間 `CloudTube/Transcode`）

| 指標 | 單位 | 什麼時候送 |
|---|---|---|
| `SplitSeconds` | 秒 | 切割完成 |
| `ChunkTranscodeSeconds` | 秒 | 每段轉完 |
| `ChunksCompleted` | 次 | 每段轉完（值 1） |
| `TaskFailures` | 次 | 任務丟例外（維度 `Queue=split/transcode`） |
| `VideosReady` / `VideosFailed` | 次 | 收尾 / 標記失敗 |
| `VideoEndToEndSeconds` | 秒 | 收尾：上傳完成到可播放 |

用 `put_metric_data`，指標累積在記憶體，每 30 秒批次送一次，省 API 呼叫。

### 6.2 儀表板 `cloudtube-transcode`（[`../deploy/monitoring.yaml`](../deploy/monitoring.yaml)，部署完就有）

| 列 | 圖表 | 資料 |
|---|---|---|
| 1 | **排隊數 vs Worker 台數**（demo 主畫面，雙 Y 軸） | split + transcode `ApproximateNumberOfMessagesVisible`、`ApproximateNumberOfMessagesNotVisible`（處理中）；ASG `GroupInServiceInstances`、`GroupDesiredCapacity` |
| 1 | BacklogPerWorker 與目標線 2 | 同 5.3 的指標運算，加水平標註線 |
| 2 | 轉檔進度 | `ChunksCompleted`（Sum／分鐘）、`VideosReady` |
| 2 | 每段轉檔時間 | `ChunkTranscodeSeconds` Average、p95 |
| 2 | 端到端時間 | `VideoEndToEndSeconds` |
| 3 | 錯誤率 | `100 * failures / (failures + completed)` 指標運算 |
| 3 | DLQ 訊息數 | 兩個 DLQ 的 `ApproximateNumberOfMessagesVisible` |
| 3 | Worker CPU | `AWS/EC2 CPUUtilization`，依 ASG 平均 |
| 3 | 警報狀態 | 下列兩個警報 |

### 6.3 警報

| 警報 | 條件 | 用途 |
|---|---|---|
| `cloudtube-split-dlq-not-empty`、`cloudtube-transcode-dlq-not-empty` | 該 DLQ 可見數 ≥ 1，1 個資料點 | 有影片轉檔失敗 |
| `cloudtube-transcode-error-rate` | 錯誤率 > 10%，連續 5 分鐘（沒有資料視為正常） | Worker 版本有問題、AMI 壞掉 |

可選：`AlarmEmail` 參數接 SNS 寄信給組員（Learner Lab 可用 SNS email 訂閱），預設不寄。

---

## 7. Learner Lab 限制與對策

| 限制 | 影響 | 對策 |
|---|---|---|
| **不能建立 IAM Role**，只能用 `LabRole` / `LabInstanceProfile` | 提案 4.1「Web 和 Worker 各一個最小權限 Role」做不到 | 兩邊都掛 `LabInstanceProfile`；範本裡另外寫一份「正式環境的最小權限政策」（Worker 只能讀 `raw/*`、`work/*`，寫 `work/*`、`hls/*`，收發兩個佇列，更新 DynamoDB 表格），用參數切換，報告時說明。**這點 A 要先確認** |
| 每區同時執行的 EC2 有上限（提案寫 9 台） | Worker 6 + Web 3 + Bastion 1 = 10，超過 | demo 時 Bastion 關機（提案本來就是平時關機），Web 上限暫設 2；或 Worker 上限 5。第 1 週和 A 一起確認實際上限 |
| vCPU 上限（約 32） | c5.large × 6 = 12 vCPU，加 Web 6 vCPU，沒問題 | — |
| Session 4 小時後機器會停 | 長時間測試會中斷 | ASG 最少 1 台，重新開 Lab 後自動恢復；佇列裡的訊息不會遺失 |
| 各自在自己的 Lab 開發 | 帳號 ID、bucket 名稱不同 | 程式只從環境變數讀資源名稱（由 CloudFormation Outputs → user-data 寫入 `/etc/cloudtube.env`），不要寫死 |

---

## 8. 測試計畫

| 層級 | 內容 | 時間 |
|---|---|---|
| 單元 | `ffmpeg_cmd.py`（畫質階梯、高於原始解析度不做）、`finalize` 串接（`TARGETDURATION`、獨立音軌 master）、段落交界時間戳連續、S3 事件解析（URL 編碼、TestEvent） | 第 1 週 |
| 本機 | `worker/local_pipeline.py` 用真實手機影片跑，hls.js 播放確認 | 第 1 週 |
| 單台 EC2 | 一台 c5.large 跑 `worker_main.py` 接真的 SQS / S3 / DynamoDB；**量一段的轉檔時間**，回頭修正 5.2 的目標值 | 第 1 週 |
| 故障注入 | ① 上傳一個損壞的檔案（例如 `head -c 1M` 截斷的 mp4）→ 3 次後進 DLQ、網頁顯示失敗 ② 轉檔中 `sudo systemctl stop` 一台 → 那段 10 分鐘內被別台重做、影片仍完成 ③ 同一則訊息處理兩次 → 完成數不會多算 | 第 2 週 |
| 擴展 | 一次丟 50 段 → 儀表板觀察加機器與縮減，錄 demo 素材 | 第 2 週 |
| 端到端 | 和 B 的網頁接起來：登入 → 上傳 → 進度條 → 播放 → 刪除 | 第 2 週 |

---

## 9. 報告用量測：分段平行轉檔的加速效果

提案的技術目標「Worker 越多轉檔越快」只寫 demo 影片。建議多做一張**加速比圖**，報告會更有說服力，成本也低：

- 同一部 10 分鐘 1080p 影片，`CHUNK_SECONDS=60` → 10 段。
- 把 ASG 期望台數固定為 1、2、3、6（先停用擴展政策），每種跑一次，記錄 `VideoEndToEndSeconds`。
- 畫兩張圖：
  1. 台數 vs 總轉檔時間（長條圖），加上「單台不切段直接轉」作為基準；
  2. 加速比 vs 台數，與理想直線比較。
- 預期：接近線性，但達不到理想值。切割、收尾是無法平行的部分（Amdahl 定律）；10 段分給 6 台時，有 4 台要做第二輪（10 ÷ 6 無條件進位 = 2 輪），所以 6 台的效果和 5 台差不多。**這可以帶出「段數最好是台數的整數倍」的觀察。**

---

## 10. 支援實驗一：結果與圖表整理

D 負責跑實驗，C 負責把原始資料變成圖表與結論。先和 D 約好資料格式，D 的 Locust 腳本才能一次就輸出可直接分析的資料。

> **依 decisions.md D2**：Learner Lab 不能用 CloudFront，實驗一只比較 **S3 直讀** 與 **自建 nginx 快取**（三種容量），CloudFront 組取消；成本表仍可用官網單價「試算」CloudFront 作為參考，但不是實測。

### 10.1 和 D 約定的原始資料格式（每個片段請求一列，CSV）

```
run_id,group,cache_mb,user_id,ts_start,video_id,seg_idx,latency_ms,bytes,status,cache_result
r01,s3,0,17,1733212801.123,v07,3,84.2,2250112,200,NA
r02,nginx,225,17,1733213503.456,v07,3,12.9,2250112,200,HIT
```

- `group` ∈ `s3`、`nginx`；`cache_mb` ∈ 112.5、225、450（nginx 才有）。
- `cache_result` 的來源：nginx 加上 `add_header X-Cache-Status $upstream_cache_status;`。
- 另外每 10 秒一列 nginx 頻寬（`ts, mbps`），用來確認沒有塞車。

### 10.2 分析腳本（`analysis/exp1/`，Python + pandas + matplotlib）

**平穩期**：預設取每輪最後 5 分鐘（10 分鐘一輪，提案預估 2～3 分鐘就平穩）。另外用「30 秒滾動命中率連續 60 秒變化小於 1 個百分點」自動檢查，兩者不一致時在圖上標出。

對應提案「結果要回答四件事」：

| 問題 | 圖表 | 內容 |
|---|---|---|
| 快取比 S3 快多少 | 圖 1：分組長條圖 | 平穩期 S3 與 nginx 三種容量的平均與 p95 下載時間；nginx 再拆「命中 / 未命中」 |
| 快取怎麼變快 | 圖 2：時間序列（雙子圖） | 上：每 10 秒的中位下載時間（S3、nginx-225MB）；下：30 秒滾動命中率（nginx） |
| 容量有多重要 | 圖 3：容量曲線 | X 軸 112.5 / 225 / 450 MB（對數刻度，每格加倍），Y 軸平穩命中率與平均下載時間；標註每次加倍的改善幅度，呈現邊際效益遞減 |
| 要花多少錢 | 表 1 + 圖 4 | S3 直讀與自建 nginx 的成本拆解（機器、S3 請求、資料傳輸），換算成「每 1,000 次觀看的成本」 |
| 附錄 | 圖 5 | nginx 頻寬時間序列，加上 c5.large 基準頻寬線，證明沒有塞車 |
| 附錄 | 圖 6 | 下載時間 CDF（S3 與 nginx 三種容量），比平均值更能看出尾端延遲 |

### 10.3 成本公式（腳本參數化，報告前到 AWS 官網確認最新單價）

```
S3 直讀      = GET 次數 × GET 單價 + 送出資料量 × 資料傳出單價
自建 nginx   = nginx 台數 × 時數 × c5.large 時價
             + 未命中次數 × GET 單價 + 未命中資料量 × S3 → nginx 跨區傳輸單價
             + 送給觀眾的資料量 × 資料傳出單價
CloudFront   = （僅試算參考，D2 不實測）送出資料量 × CloudFront 傳出單價 + HTTPS 請求數 × 請求單價
```

提案寫「以真實上線的價格計算」：實驗中觀眾和 nginx 在同一個 AZ，傳輸免費，但真實上線時觀眾在網際網路上，所以送給觀眾的資料量要用「傳出到網際網路」的單價計。這點在投影片上要寫清楚。

### 10.4 圖表風格

固定配色（S3、nginx 各容量每張圖同色）；軸標題附單位；每張圖下方一句話結論（例如「平穩後 nginx 命中時下載時間約為 S3 的 1/x」）。數字從實際資料算出來再填，不要先寫預期值。

---

## 11. 時程（今天 12/3，第 1 週剩 3 天）

| 週次 | C 的工作 | 完成標準 |
|---|---|---|
| **第 1 週**（～12/6） | ✅ 本機管線原型<br>✅ `worker_main.py` 主迴圈 + 切割 + 分段 + 收尾<br>✅ 自己的 Lab 建 2 個佇列、2 個 DLQ、DynamoDB 表、S3 事件<br>✅ 一台 c5.large 跑通，量一段的轉檔時間<br>✅ 依 contracts.md 對齊路徑、欄位、訊息格式 | 上傳到 S3 → 自動產生 `master.m3u8` → hls.js 能播；壞檔進 DLQ |
| **第 2 週**（12/7～12/13） | □ 交給 A：Worker AMI 安裝步驟、systemd、`infra/worker.yaml`<br>□ Worker ASG 擴展政策、縮減保護<br>□ 自訂指標、儀表板、警報<br>□ 故障注入與擴展測試；錄儀表板畫面<br>□ 和 B 的網頁端到端測試<br>□ 和 D 確認實驗一資料格式（第 10.1 節）| CloudFormation 一鍵部署後，上傳影片會自動擴展、儀表板有資料 |
| **第 3 週**（12/14～12/20） | □ 實驗一分析腳本、6 張圖、成本表<br>□ 第 9 節的加速比量測<br>□ 協助 A 在整合環境修 Worker 相關問題 | 圖表與結論交給全組 |
| **第 4 週**（12/21～12/23） | □ 投影片：分段平行轉檔、自動擴展、實驗一圖表<br>□ 12/22 排練 | |

---

## 12. 交接清單

**需要 A 提供**
- [ ] 私有子網路 ID、Worker Security Group（只需要對外連線，進站只開 Bastion 的 22）
- [ ] S3 / DynamoDB Gateway Endpoint（大檔不經 NAT）
- [ ] Learner Lab 能不能用 `SetInstanceProtection`、同區 EC2 台數上限
- [ ] Worker AMI：Amazon Linux 2023 + ffmpeg（AL2023 套件庫沒有 ffmpeg，用 johnvansickle 的靜態編譯版本）+ uv + repo 程式碼放 `/opt/cloudtube`（`uv sync --frozen --no-default-groups --group worker`）
- [ ] Worker 根磁碟 gp3 **≥ 30 GB**（5 GB 原始檔 + 分段 + 轉檔暫存）

**需要和 B 對齊**
- [ ] 第 2.1 節 S3 路徑、第 2.2 節 DynamoDB 欄位、第 1.1 節狀態值
- [ ] 進度 API 回傳 `{status, done: len(done_chunks), total: total_chunks}`
- [ ] 播放頁用 `hls_master_key` 組 `/videos/...` 相對網址（經 nginx，D2）；首頁縮圖用 `thumbnail_key`
- [ ] 刪除影片時清三個前綴

**需要 D 提供**
- [ ] 實驗一原始資料（第 10.1 節格式）、每輪的起訖時間、機器使用時數

---

## 13. 投影片大綱（C 的部分，約 5～6 張）

1. **問題**：一台機器轉 60 分鐘 1080p 要很久 → 把影片切開，讓多台一起轉。
2. **流程圖**：切割（`-c copy`，幾秒）→ SQS → N 台 Worker → 串接播放清單（不重新編碼）。
3. **三個正確性問題怎麼解**：
   - Worker 中途掛掉 → 可見逾時，別台重做；
   - 同一段做兩次 → 固定檔名 + 集合計數；
   - 壞檔一直重試 → 3 次後進 DLQ，網頁顯示失敗。
4. **為什麼合併不用重新編碼、交界怎麼做到無縫**：關鍵影格對齊（每 6 秒）＋保留原始時間戳＋聲音獨立音軌；附上「改進前交界聲音空 50 毫秒 → 改進後時間戳完全連續」的量測（第 3.6 節）。
5. **自動擴展**：BacklogPerWorker 指標、目標值 2，儀表板截圖（排隊數上升 → 台數上升 → 排隊數下降）。
6. **成果**：加速比圖（第 9 節）＋ 實驗一的關鍵圖表（第 10 節）。

---

## 14. AWS 部署步驟（你需要在 AWS 上動手的部分）

> 所有步驟都在 **AWS Academy Learner Lab、us-east-1**。分三個階段：第 1 週在自己的 Lab 手動建（快速開發），第 2 週做成 AMI + ASG，最後由 A 的 CloudFormation 一鍵部署到整合環境。
> 指令都在 **AWS CloudShell** 執行（主控台右上角的終端機圖示），不用在自己電腦設定金鑰。

### 階段 1：開發環境（第 1 週）

**1-1 開啟 Lab**
1. AWS Academy → Learner Lab → **Start Lab**，等左上角燈號變綠 → 點 **AWS** 進主控台。
2. 右上角區域選 **N. Virginia（us-east-1）**。

**1-2 建 S3、SQS、DLQ、DynamoDB、S3 事件通知（一支腳本）**
1. repo 是私有的，CloudShell 無法直接 `git clone`。先在 GitHub 網頁 Code → **Download ZIP**，再到 CloudShell 右上角 Actions → **Upload file** 上傳，然後：
   ```bash
   unzip -q cloudtube-*.zip && mv cloudtube-*/ cloudtube && cd cloudtube/worker/dev
   ```
2. 執行：
   ```bash
   bash dev-setup.sh
   ```
3. 最後印出的 `cloudtube.env` 先存起來，下一步會用到。（舊版腳本建的 `ct-dev-*` 資源可用 `PREFIX=ct-dev bash dev-teardown.sh` 刪掉）
4. 到主控台檢查：SQS 有 4 個佇列（`cloudtube-dev-split`、`cloudtube-dev-transcode` 和兩個 `-dlq`），點 `cloudtube-dev-transcode` →「Dead-letter queue」分頁應指向 `cloudtube-dev-transcode-dlq`、最大接收次數 3。

**1-3 開一台開發用 Worker EC2**
EC2 → Launch instance：

| 欄位 | 值 |
|---|---|
| Name | `cloudtube-dev-worker` |
| AMI | Amazon Linux 2023 |
| Instance type | `c5.large` |
| Key pair | `vockey`（Lab 內建；私鑰在 Learner Lab 的 AWS Details → Download PEM） |
| Network | 預設 VPC、公有子網路、Auto-assign public IP 開（第 1 週先求簡單，第 2 週才放進私有子網路） |
| Security group | 只開 SSH 22，來源選 **My IP** |
| Storage | gp3 **30 GB** |
| Advanced → IAM instance profile | **LabInstanceProfile**（沒有這個就讀不到 S3 / SQS） |

**1-4 在 EC2 上安裝環境**（EC2 → 選機器 → Connect → EC2 Instance Connect）
1. 安裝 ffmpeg 靜態版：
   ```bash
   cd /tmp && curl -LO https://johnvansickle.com/ffmpeg/releases/ffmpeg-release-amd64-static.tar.xz && tar xf ffmpeg-release-amd64-static.tar.xz && sudo cp ffmpeg-*-static/ffmpeg ffmpeg-*-static/ffprobe /usr/local/bin/
   ```
2. 安裝 uv 與程式碼（放在約定的 `/opt/cloudtube`）。程式碼經由 S3 傳到 EC2（CloudShell 先執行 `cd ~ && zip -qr cloudtube.zip cloudtube && aws s3 cp cloudtube.zip s3://cloudtube-dev-raw-<帳號ID>/code/`）：
   ```bash
   curl -LsSf https://astral.sh/uv/install.sh | sh && source ~/.bashrc
   ```
   ```bash
   aws s3 cp s3://cloudtube-dev-raw-<帳號ID>/code/cloudtube.zip /tmp/ && sudo unzip -q /tmp/cloudtube.zip -d /opt && sudo chown -R ec2-user /opt/cloudtube（開發時用 ec2-user；正式服務用 cloudtube 使用者，程式碼唯讀）
   ```
   ```bash
   cd /opt/cloudtube && uv sync --frozen --no-default-groups --group worker
   ```
3. 放設定檔，把 1-2 的 `cloudtube.env` 內容貼進去：
   ```bash
   sudo nano /etc/cloudtube.env
   ```
4. 先用本機管線確認 ffmpeg 正常，並量 c5.large 的轉檔速度（第 5.2 節要用）：
   ```bash
   cd /opt/cloudtube && .venv/bin/python worker/local_pipeline.py 你的測試影片.mp4 /tmp/t 120
   ```

**1-5 端到端測試**（`worker_main.py` 完成後）
1. 在 EC2 執行：
   ```bash
   cd /opt/cloudtube && set -a && . /etc/cloudtube.env && set +a && .venv/bin/python -m worker
   ```
2. 在 CloudShell 模擬 Web：**先建 DynamoDB 項目**（依約定 Worker 不建立項目，沒有項目的上傳會被略過），再上傳影片：
   ```bash
   aws dynamodb put-item --table-name cloudtube-dev-videos --item '{"video_id":{"S":"test-0001"},"title":{"S":"test"},"owner_sub":{"S":"dev"},"size_bytes":{"N":"0"},"created_at":{"S":"'$(date -u +%Y-%m-%dT%H:%M:%SZ)'"},"status":{"S":"UPLOADING"},"views":{"N":"0"}}'
   ```
   ```bash
   aws s3 cp test.mp4 s3://cloudtube-dev-raw-<帳號ID>/uploads/test-0001/source
   ```
3. 確認 `s3://cloudtube-dev-hls-<帳號ID>/videos/test-0001/master.m3u8` 出現，DynamoDB 狀態變成 `READY`。
4. 下載整個資料夾到電腦，用 hls.js demo 頁面或 VLC 播 `master.m3u8`。

### 階段 2：Worker AMI + ASG + 擴展 + 儀表板（第 2 週）

**2-1 做 Worker AMI**
1. 把 `worker/deploy/cloudtube-worker.service` 裝成 systemd 服務，確認開機會自動啟動：
   ```bash
   sudo cp /opt/cloudtube/worker/deploy/cloudtube-worker.service /etc/systemd/system/ && sudo systemctl daemon-reload && sudo systemctl enable --now cloudtube-worker
   ```
2. **刪掉** `/etc/cloudtube.env`（改由 Launch Template 的 user-data 寫入，AMI 才能在不同環境共用）。
3. EC2 → 選機器 → Actions → Image and templates → **Create image**，名稱 `cloudtube-worker-v1`。

**2-2 Launch Template**（EC2 → Launch Templates → Create）
- AMI：`cloudtube-worker-v1`；類型 `c5.large`；IAM instance profile：`LabInstanceProfile`；Security group：Worker-SG（A 建的）；磁碟 30 GB。
- Advanced → User data：
  ```bash
  #!/bin/bash
  cat > /etc/cloudtube.env <<'ENV'
  （貼上 cloudtube.env 內容）
  ENV
  systemctl restart cloudtube-worker
  ```

**2-3 Worker ASG**（EC2 → Auto Scaling Groups → Create）
- Launch template：上一步；子網路：**兩個 AZ 的私有子網路**（A 的 VPC；私有子網路要有 NAT 和 S3 / DynamoDB Gateway Endpoint）。
- Desired 1、Min 1、Max 6。
- **Enable group metrics collection within CloudWatch：打勾**（沒打勾就沒有 `GroupInServiceInstances`，擴展政策會失效）。
- 擴展政策先選 None，下一步用 CLI 加。

**2-4 加擴展政策**（CloudShell）：把第 5.3 節的指標運算寫成 `scaling.json`，佇列名稱和 ASG 名稱換成實際值：
```bash
aws autoscaling put-scaling-policy --auto-scaling-group-name cloudtube-worker-asg --policy-name backlog-per-worker --policy-type TargetTrackingScaling --estimated-instance-warmup 90 --target-tracking-configuration file://scaling.json
```
（之後會補上 `infra/scaling.json` 範本。）

**2-5 儀表板與警報**
- CloudWatch → Dashboards → Create `CloudTube-Transcode`，依第 6.2 節加圖表；或用 CLI：
  ```bash
  aws cloudwatch put-dashboard --dashboard-name CloudTube-Transcode --dashboard-body file://dashboard.json
  ```
- CloudWatch → Alarms → Create：`cloudtube-dev-transcode-dlq` 的 `ApproximateNumberOfMessagesVisible >= 1`，1 個資料點；split DLQ 同樣一個。

**2-6 驗證擴展**：一次上傳 3～5 部影片（`CHUNK_SECONDS=30`），在儀表板看排隊數上升 → 3～5 分鐘後 Worker 加機器 → 排隊數下降 → 約 15 分鐘後縮回 1 台。這段畫面直接錄成 demo 素材。

### 階段 3：整合部署（第 3 週，交給 A）

1. 把上面手動建的東西寫進 `infra/worker.yaml`（第 4、5.3、6 節的片段），A 合併進主範本。
2. Worker AMI 在整合用的那個 Lab 重做一次（AMI 不會跨帳號共用；或由 A 在範本裡用 user-data 安裝，但開機會慢 1～2 分鐘）。
3. A 執行一鍵部署後，C 照 1-5、2-6 再驗證一次。

### 省額度提醒
- 每天結束：**End Lab** 會停 EC2，但 NAT Gateway、ALB 仍會計費。不用整合環境時，請 A 刪掉整個 stack。
- 第 1 週的開發資源用完執行 `bash worker/dev/dev-teardown.sh`，開發用 EC2、AMI 到主控台手動刪。
- 開發 Worker 不轉檔時就 **Stop**；c5.large 一小時約 0.085 美元。

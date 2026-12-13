# 組員 C 對 contracts.md 的修改提議（待全組確認）

> 這份是**提議**，還沒改進 [`docs/contracts.md`](../../docs/contracts.md)。依 README 規則，約定的修改要由相關組員 review。
> 確認後由 C 開 PR 改 contracts.md，並把和提案不同的部分記進 decisions.md。
> Worker 程式目前已照下面的提議實作；在全組確認前，contracts.md 上已寫明的部分全部照原約定。

## 需要 review 的人

| 提議 | 影響誰 |
|---|---|
| P1 聲音獨立音軌、P2 不加 DISCONTINUITY、P3 聲音位元率 | B（播放器）、D（實驗一的片段大小） |
| P4 不產生高於原片的畫質 | B（畫質選單要依 master.m3u8 動態顯示） |
| P5 Worker 內部欄位 | B（只要知道「看到這些欄位不用理」） |
| ~~P6 DLQ 環境變數~~（撤回） | — |
| P7 暫存改到 `/var/tmp` | A（env 檔加一行） |

---

## P1. 第 3 節 S3：新增聲音音軌路徑

| bucket | 路徑 | 寫入者 | 讀取者 |
|---|---|---|---|
| hls | `videos/{video_id}/audio/index.m3u8` | Worker | nginx 快取 |
| hls | `videos/{video_id}/audio/a_{n:04d}.ts` | Worker | nginx 快取 |

Content-Type 與其他 `.m3u8` / `.ts` 相同。沒有聲音的影片不會有 `audio/`。

## P2. 第 6 節：聲音不跟著分段，段與段之間**不加** `#EXT-X-DISCONTINUITY`

原約定：每段影像、聲音一起轉，`index.m3u8` 段與段之間加 `#EXT-X-DISCONTINUITY`。

**問題（Lab 實測）**：每段各自編碼 AAC，開頭有編碼器預熱、切點不在音框邊界，段落交界出現約 50 ms 的聲音空隙，影像時間戳也差 1～2 格，播放時交界處明顯「頓一下」。

**改成**：

1. 切割時只切影像，而且**保留原始時間戳**（不 reset），轉檔時 `-copyts` 原樣沿用 → 各段在整部影片的時間軸上首尾相接。
2. 聲音在切割步驟**整部一次**轉成 AAC 128 kbps 立體聲 HLS（獨立音軌）。c5.large 上 3 分鐘影片只要約 1.3 秒，不影響總時間。
3. `master.m3u8` 用 `#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="aud"` 宣告音軌，每個 `#EXT-X-STREAM-INF` 帶 `AUDIO="aud"`，`#EXT-X-VERSION:4`。
4. `index.m3u8` 依段號串接各段的 `c{idx:04d}.m3u8`，**不加** `#EXT-X-DISCONTINUITY`（時間戳本來就連續；HLS 規範也要求獨立音軌與影像的 DISCONTINUITY 位置一致，聲音不切段就不能加）。結尾仍有 `#EXT-X-ENDLIST`。
5. 每段最後 2 秒內不再強制關鍵影格，避免每段結尾多出一個零點幾秒的小片段。

**驗證**：moto 端到端測試逐一檢查段落交界的 PTS / DTS 剛好差一格；Chromium + hls.js 跨過每個交界都沒有卡頓；Lab 上 197.7 秒影片 7 段實際播放確認。

## P3. 第 6 節：聲音位元率改成單一 128 kbps

原約定 360p / 720p / 1080p 各配 96 / 128 / 192 kbps。改成獨立音軌後三種畫質共用同一條聲音，所以只有一種位元率。表格改成：

| rendition | 解析度 | 影像位元率 |
|---|---|---|
| `360p` | 640×360 | 800 kbps |
| `720p` | 1280×720 | 2800 kbps |
| `1080p` | 1920×1080 | 5000 kbps |

聲音：AAC 128 kbps、48 kHz 立體聲，三種畫質共用。`BANDWIDTH` 已包含聲音。

## P4. 第 6 節「原片低於 1080p 時是否仍產生 1080p」：**不產生**

- 以**短邊**判斷（直拍影片 1080×1920 視為 1080p）；原片短邊低於某畫質就跳過那個畫質，至少產生 360p。
- 放大不會變清楚，只會多花轉檔時間與儲存空間。
- `master.m3u8` 只列出實際產生的畫質，**播放器的畫質選單請依 master.m3u8 的內容動態產生**（hls.js 的 `hls.levels`），不要寫死三個。
- 直拍影片的 `RESOLUTION` 是轉正後的寬×高（例如 `1080x1920`）。

## P5. 第 4 節 DynamoDB：Worker 內部欄位

下列欄位由 Worker 寫入、只給 Worker 自己用，Web 不需要讀，列出來是為了讓大家知道「看到不用理」：

| 欄位 | 型別 | 說明 |
|---|---|---|
| `renditions` | L | 實際產生的畫質，例如 `["360p","720p"]` |
| `resolutions` | M | 每種畫質的輸出解析度 |
| `width`、`height` | N | 原片轉正後的解析度 |
| `has_audio` | BOOL | |
| `thumbnail_key`、`hls_master_key` | S | 縮圖、主播放清單的 S3 key（路徑仍照第 3 節） |
| `split_at`、`ready_at`、`failed_at` | S | 各階段時間（UTC ISO），和 `created_at` 一起算端到端轉檔時間 |

另外約定兩點 Worker 的行為：

- **Worker 只更新、不建立項目**。上傳事件來時 DynamoDB 沒有這部影片（Web 沒建，或已被刪除），就略過並刪掉訊息。所以手動測試時要先建 `UPLOADING` 項目再上傳。
- 所有 Worker 的寫入都帶 `attribute_exists(video_id)` 條件，影片被刪除後不會被 Worker 寫回來。

## P6. ~~第 7 節：新增兩個 DLQ 環境變數~~（12/13 撤回，不需要改約定）

> Worker 現在從 `cloudtube-split`、`cloudtube-transcode` 的 `RedrivePolicy` 自動找到 DLQ（SPEC SQS-01.3、01.4 已設定），env 檔不用多兩個變數，DEP-03.2 維持原樣。下面兩個變數保留為**選填**，只在想指定別的 DLQ 時用。以下是原提議，留作紀錄。

| Stack 輸出 | 環境變數 | Web | Worker |
|---|---|---|---|
| `SplitDlqUrl` | `SPLIT_DLQ_URL` | | ✓ |
| `TranscodeDlqUrl` | `TRANSCODE_DLQ_URL` | | ✓ |

用途：Worker 整台掛掉時，沒有程式能把影片標記 FAILED，訊息逾時 3 次後被 SQS 移到 DLQ。Worker 的背景執行緒每 60 秒看一次 DLQ，把裡面的影片標成 `FAILED`（不刪訊息，DLQ 數量仍看得到，可以接警報）。主佇列沒有 RedrivePolicy、也沒設這兩個變數時，清掃功能自動停用，其他功能不受影響。

## P7. 第 7 節「暫存檔寫到 `/tmp`」：Amazon Linux 2023 的 `/tmp` 是記憶體（tmpfs）

Worker 已照約定把暫存預設放在 `/tmp/cloudtube`（環境變數 `TMP_ROOT` 可改）。但 AL2023 預設把 `/tmp` 掛成 tmpfs，大小約是記憶體的一半，c5.large（4 GB）只有約 1.9 GB。切割時要同時放原始檔與所有分段（約原始檔的 2 倍），提案允許最大 5 GB 的影片，會放不下。請 A 在 Worker 機器上用 `df -h /tmp` 確認，並擇一：

1. **（建議）** 約定改成「暫存寫到 `/var/tmp`」，`/etc/cloudtube.env` 設 `TMP_ROOT=/var/tmp/cloudtube`（根磁碟，SPEC DEP-02.6 為 20 GB）；systemd 不用改，`cloudtube` 使用者對 `/var/tmp` 本來就可寫。
2. 保留 `/tmp`，但在 AMI 停用 tmpfs（`sudo systemctl mask tmp.mount`），讓 `/tmp` 回到根磁碟。

12/13 補充：SPEC DEP-02.6 的根磁碟是 20 GB，扣掉系統約剩 15 GB，可處理最大約 7 GB 的影片，夠用。Worker 已在切割前檢查剩餘空間，不夠時標 `FAILED` 並在 `error` 寫明原因，不會切到一半才失敗。交接細節見 [`infra-handoff.md`](infra-handoff.md) 第 3 節。

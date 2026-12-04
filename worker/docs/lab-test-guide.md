# Learner Lab 端到端測試：從上傳影片到在本機播放

> 適用：`worker/` 目前的版本（照 `docs/contracts.md` 命名）。
> **不需要在電腦裝 AWS CLI**，影片也**不會存進 CloudShell**（CloudShell 只有 1 GB，放不下）：
> - 影片上傳、成果下載：用瀏覽器在 **S3 主控台**操作。
> - 打包成果：在 **EC2**（磁碟 30 GB）上做。
> - CloudShell 只下指令（建資料庫項目、在 S3 裡複製檔案），檔案不經過它。
>
> 下文的 `test2.mp4` 換成你的影片檔名即可（mov 也可以）。

整體流程：

```
電腦 ──S3 主控台上傳──▶ raw/incoming/test2.mp4
                         │ CloudShell：建 DynamoDB 項目，在 S3 裡複製到 uploads/{VID}/source
                         ▼
               S3 事件 ──▶ SQS ──▶ EC2 Worker（切割 → 轉檔 → 合併）──▶ hls/videos/{VID}/
                                                                       │ EC2：打包成 zip
電腦 ◀──S3 主控台下載── raw/downloads/{VID}.zip ◀─────────────────────────┘
  └─▶ 解壓縮 → python -m http.server → 瀏覽器開 player.html 播放
```

**三個視窗，各做各的事：**

| 視窗 | 怎麼認 | 用途 |
|---|---|---|
| **S3 主控台**（瀏覽器） | AWS 網頁 → S3 | 上傳影片、下載成果 |
| **CloudShell** | 提示字元 `~ $` | 下指令（第 1、3、4、7 步） |
| **EC2**（Instance Connect） | 提示字元 `[ec2-user@ip-… ~]$` | 跑 Worker（第 2 步）、打包成果（第 5 步） |

---

## 0. 開 Lab

AWS Academy → Learner Lab → **Start Lab**，等燈號變綠 → 點 **AWS** 進主控台，右上角區域選 **N. Virginia（us-east-1）**。

---

## 1. CloudShell：設定變數、確認資源在

開 CloudShell（主控台上方的終端機圖示）。**CloudShell 重開或閒置斷線後，要重新執行這一步。**

```bash
ACCT=$(aws sts get-caller-identity --query Account --output text); RAW=cloudtube-dev-raw-$ACCT; HLS=cloudtube-dev-hls-$ACCT; TABLE=cloudtube-dev-videos; echo $RAW $HLS
```

確認資源都在（應該看到兩個 bucket，表的狀態 `"ACTIVE"`）：

```bash
aws s3 ls | grep cloudtube-dev; aws dynamodb describe-table --table-name $TABLE --query Table.TableStatus
```

順便清一下 CloudShell 之前留下的大檔案（不影響任何東西）：

```bash
cd ~ && rm -rf ~/out ~/out.zip ~/*.zip ~/*.mp4 ~/*.mov; df -h ~ | tail -1
```

> bucket 或表不見了：先做附錄 A 重建。

---

## 2. EC2：啟動 Worker

1. 主控台 → EC2 → 開發用那台（`cloudtube-dev-worker`）若是 Stopped，**Instance state → Start**。
2. 選這台 → **Connect → EC2 Instance Connect → Connect**。
3. 確認程式和設定檔都在（第一次或程式有更新時，先做附錄 B）：

   ```bash
   ls /opt/cloudtube/worker/__main__.py && grep -E "RAW_BUCKET|VIDEOS_TABLE|CHUNK_SECONDS" /etc/cloudtube.env
   ```

   `CHUNK_SECONDS` 建議是 `30`（短影片才切得出多段，看得到段落交界）。

   > 暫存檔預設寫到 `/tmp/cloudtube`（照約定）。Amazon Linux 2023 的 `/tmp` 是記憶體（c5.large 約 1.9 GB），測試影片超過約 1 GB 時，在 `/etc/cloudtube.env` 加一行 `TMP_ROOT=/var/tmp/cloudtube` 改放磁碟。

4. 停掉可能還在背景跑的舊版，然後在前景啟動新版：

   ```bash
   pkill -f "worker/worker|-m worker" ; cd /opt/cloudtube && set -a && . /etc/cloudtube.env && set +a && .venv/bin/python -m worker
   ```

   看到 `Worker 開始：split=... transcode=...` 就好。**這個分頁保持開著**，進度都會顯示在這裡。

---

## 3. 上傳影片

**3-1 S3 主控台上傳（瀏覽器）**

主控台 → **S3** → 點 `cloudtube-dev-raw-<帳號ID>` →
- 沒有 `incoming/` 資料夾的話：**Create folder** → 名稱 `incoming` → Create。
- 點進 `incoming/` → **Upload** → **Add files** 選 `test2.mp4` → **Upload**，等到顯示 Succeeded。

> 放在 `incoming/` 不會觸發轉檔（事件通知只看 `uploads/`），所以可以先傳好再說。

**3-2 CloudShell：產生影片 ID、模擬網站建立 DynamoDB 項目**

Worker 只更新、不建立項目；沒有這一步，上傳會被略過。

```bash
VID=$(python3 -c "import uuid;print(uuid.uuid4().hex)"); echo $VID
```

把印出來的 32 字元 ID **複製下來**，第 5 步在 EC2 要用。

```bash
aws dynamodb put-item --table-name $TABLE --item '{"video_id":{"S":"'$VID'"},"title":{"S":"test2"},"owner_sub":{"S":"dev"},"size_bytes":{"N":"0"},"created_at":{"S":"'$(date -u +%Y-%m-%dT%H:%M:%SZ)'"},"status":{"S":"UPLOADING"},"views":{"N":"0"}}'
```

**3-3 CloudShell：在 S3 裡複製到約定的路徑，觸發轉檔**

這是 S3 內部複製，檔案不會經過 CloudShell 的磁碟。

```bash
aws s3 cp s3://$RAW/incoming/test2.mp4 s3://$RAW/uploads/$VID/source
```

> 注意是 `s3://`（兩條斜線）。

---

## 4. 看進度

- **EC2 分頁**依序會出現：`收到 split 任務` → `切成 N 段` → 每段 `第 i 段完成，進度 x/N` → `READY（N 段 × 3 種畫質…）`。
- **CloudShell** 也可以查（重複執行，直到 `status` 變成 `READY`）：

  ```bash
  aws dynamodb get-item --table-name $TABLE --key '{"video_id":{"S":"'$VID'"}}' --query 'Item.{status:status.S,done:done_chunks.NS,total:total_chunks.N,error:error.S}'
  ```

| 狀態 | 意思 |
|---|---|
| `UPLOADING` | 還沒被 Worker 接到（確認 EC2 上的 Worker 有在跑） |
| `SPLITTING` | 切割中 |
| `TRANSCODING` | 轉檔中，`done` 是已完成的段號，`total` 是總段數 |
| `READY` | 完成 |
| `FAILED` | 失敗，`error` 是原因 |

大約時間（1 台 c5.large、`CHUNK_SECONDS=30`）：每 30 秒影片約 1 分鐘，3 分鐘影片約 6 分鐘。

---

## 5. EC2：把成果打包成 zip，放到 S3

變成 `READY` 後，在 EC2 分頁按 `Ctrl+C` 停掉 Worker（或另開一個 Instance Connect 分頁），執行下面兩行。**第一行的 `貼上你的VID` 換成 3-2 複製的 ID**：

```bash
VID=貼上你的VID
```

```bash
ACCT=$(aws sts get-caller-identity --query Account --output text) && D=/var/tmp/cloudtube/out-$VID && rm -rf $D && aws s3 cp s3://cloudtube-dev-hls-$ACCT/videos/$VID/ $D/ --recursive --quiet && cp /opt/cloudtube/worker/tools/player.html $D/ && (cd $D && zip -qr ../$VID.zip .) && aws s3 cp /var/tmp/cloudtube/$VID.zip s3://cloudtube-dev-raw-$ACCT/downloads/$VID.zip && rm -rf $D /var/tmp/cloudtube/$VID.zip && echo ok
```

印出 `ok` 就好。（`zip` 找不到的話先執行 `sudo dnf install -y zip`。）

---

## 6. 下載到電腦、播放

**6-1 S3 主控台下載（瀏覽器）**：S3 → `cloudtube-dev-raw-<帳號ID>` → `downloads/` → 勾選 `<VID>.zip` → **Download**。

**6-2 解壓縮**：在下載資料夾對 zip 按右鍵 → **全部解壓縮**。裡面會有：

```
master.m3u8      主播放清單（播放器載入這個）
player.html      測試播放器
thumb.jpg        縮圖
360p\  720p\  1080p\   各畫質：index.m3u8、每段的 c0000.m3u8、c0000_000.ts …
audio\           獨立音軌：index.m3u8、a_0000.ts …
```

（原片低於 1080p 就不會有 `1080p\`；沒有聲音就不會有 `audio\`。）

**6-3 開本機網頁伺服器**：進入解壓縮後的資料夾 → 在檔案總管上方的**網址列**輸入 `cmd` 按 Enter → 在跳出的黑色視窗輸入：

```bash
python -m http.server 8000
```

> 出現「找不到 python」或打開 Microsoft Store：到 Store 安裝 **Python 3.12**，裝完關掉黑色視窗再做一次 6-3。

**6-4 播放**：用 Chrome 開 <http://localhost:8000/player.html>（一定要用這個 http 網址開，**不能**直接雙擊 html 檔）。測完在黑色視窗按 `Ctrl+C` 停止。

要確認的項目：

| # | 檢查 | 預期 |
|---|---|---|
| 1 | 頁面下方訊息 | `載入成功：3 種畫質 …`、`段落交界：30.0、60.0 …` |
| 2 | 從頭播放 | 有畫面、有聲音 |
| 3 | 連按幾次「跳到下一個段落交界前 3 秒」 | 每次跨過交界都**不卡、不跳、聲音不斷** |
| 4 | 畫質選單選 360p / 720p / 1080p | 畫質改變，`目前：` 跟著變 |
| 5 | F12 → Network → No throttling 改成 Slow 4G | 「自動」會降到 360p |
| 6 | 開 <http://localhost:8000/thumb.jpg> | 影片中的一格畫面 |

有問題時截圖頁面下方的訊息，連同 EC2 分頁最後幾行一起回報。

---

## 7. 壞檔測試（DLQ）

先在 EC2 分頁重新啟動 Worker（第 2 步第 4 點的指令）。然後在 CloudShell（壞檔只有幾個位元組，可以直接從 CloudShell 傳）：

```bash
VID2=$(python3 -c "import uuid;print(uuid.uuid4().hex)"); echo "not a video" > ~/bad.mp4
```

```bash
aws dynamodb put-item --table-name $TABLE --item '{"video_id":{"S":"'$VID2'"},"title":{"S":"bad"},"status":{"S":"UPLOADING"},"created_at":{"S":"'$(date -u +%Y-%m-%dT%H:%M:%SZ)'"}}' && aws s3 cp ~/bad.mp4 s3://$RAW/uploads/$VID2/source
```

EC2 分頁會看到同一個任務嘗試 3 次（每次間隔約 30 秒），第 3 次後標記 FAILED。約 2 分鐘後：

```bash
aws dynamodb get-item --table-name $TABLE --key '{"video_id":{"S":"'$VID2'"}}' --query 'Item.{status:status.S,error:error.S}'
```

預期 `status` 是 `FAILED`，`error` 寫著讀不了這個檔案。再到主控台 → **SQS → `cloudtube-dev-split-dlq`**，「Messages available」應該是 **1**（訊息留在 DLQ 方便除錯，不會被刪）。

---

## 8. 測完

- EC2 分頁按 `Ctrl+C` 停掉 Worker（會顯示 `做完目前的任務就結束` → `Worker 結束`）。
- 主控台把 EC2 **Stop**（c5.large 一小時約 0.085 美元）。
- S3 上這次的測試檔要清掉的話（CloudShell）：

  ```bash
  for P in s3://$HLS/videos/$VID/ s3://$RAW/uploads/$VID/ s3://$RAW/chunks/$VID/; do aws s3 rm $P --recursive --quiet; done; aws s3 rm s3://$RAW/downloads/$VID.zip; aws dynamodb delete-item --table-name $TABLE --key '{"video_id":{"S":"'$VID'"}}'
  ```

  `incoming/test2.mp4` 可以留著，下次直接從 3-2 開始，不用再上傳。

---

## 附錄 A：重建開發用資源（bucket、佇列、DLQ、DynamoDB 表）

1. 從 GitHub 下載的 ZIP 解壓縮後，找到 `worker\dev\dev-setup.sh`。
2. CloudShell → Actions → **Upload file** → 選 `dev-setup.sh`（只有幾 KB）。
3. 執行：

   ```bash
   bash ~/dev-setup.sh
   ```

4. 最後印出的 `cloudtube.env` 內容複製起來，附錄 B 第 4 步要貼到 EC2。

## 附錄 B：在 EC2 安裝或更新 Worker 程式

1. GitHub 上的 repo → 分支切到要測的版本（例如 `main` 或 `worker/...`）→ **Code → Download ZIP**（不用解壓縮）。
2. S3 主控台 → `cloudtube-dev-raw-<帳號ID>` → 建資料夾 `code` → 進去 **Upload** 剛下載的 ZIP。（`code/` 不會觸發轉檔；下面的指令會取 `code/` 裡**最新上傳**的那個 ZIP。）
3. 在 EC2（Instance Connect）下載並放到 `/opt/cloudtube`：

   ```bash
   ACCT=$(aws sts get-caller-identity --query Account --output text) && Z=$(aws s3 ls s3://cloudtube-dev-raw-$ACCT/code/ | grep "\.zip$" | sort | tail -1 | awk '{print $4}') && echo "使用 $Z" && aws s3 cp "s3://cloudtube-dev-raw-$ACCT/code/$Z" /tmp/cloudtube.zip && rm -rf /tmp/ct && unzip -q /tmp/cloudtube.zip -d /tmp/ct && sudo rm -rf /opt/cloudtube && sudo mv /tmp/ct/*/ /opt/cloudtube && sudo chown -R ec2-user /opt/cloudtube && echo ok
   ```

   第一次的話先裝 uv（裝過會直接跳過）：

   ```bash
   command -v uv || (curl -LsSf https://astral.sh/uv/install.sh | sh && source ~/.bashrc)
   ```

   安裝依賴（第一次會自動下載 Python 3.12）：

   ```bash
   cd /opt/cloudtube && uv sync --frozen --no-default-groups --group worker
   ```

4. 第一次的話建立設定檔，貼上附錄 A 的 `cloudtube.env`，把 `CHUNK_SECONDS` 改成 `30`（`Ctrl+O` Enter 存檔、`Ctrl+X` 離開）：

   ```bash
   sudo nano /etc/cloudtube.env
   ```

5. ffmpeg 若還沒裝（`ffmpeg -version` 找不到）：

   ```bash
   cd /tmp && curl -LO https://johnvansickle.com/ffmpeg/releases/ffmpeg-release-amd64-static.tar.xz && tar xf ffmpeg-release-amd64-static.tar.xz && sudo cp ffmpeg-*-static/ffmpeg ffmpeg-*-static/ffprobe /usr/local/bin/
   ```

完成後回到第 2 步啟動 Worker。

## 常見問題

| 症狀 | 原因 / 解法 |
|---|---|
| CloudShell 出現 `syntax error near unexpected token` | 貼到別的語法的指令；本文件的指令都是 bash，直接貼在 CloudShell 或 EC2 |
| `$RAW`、`$VID` 是空的（路徑變成 `s3:///…`） | CloudShell 重開過，重做第 1 步；`VID` 要重新設成原本那串（`VID=原本的ID`） |
| 狀態一直是 `UPLOADING` | EC2 上的 Worker 沒在跑，或 3-3 的目標路徑不是 `uploads/{VID}/source` |
| EC2 顯示「在 DynamoDB 不存在…略過切割」 | 漏了 3-2，或 3-2、3-3 的 `$VID` 不一樣 |
| EC2 顯示 `缺少環境變數 …` | `/etc/cloudtube.env` 沒設好（附錄 B 第 4 步） |
| 3-3 說 `does not exist` | `incoming/` 裡的檔名和指令不同（大小寫也要一樣），到 S3 主控台確認 |
| 播放器空白、訊息是 `manifestLoadError` | 不是從 `http://localhost:8000` 開，或 `player.html` 不在 `master.m3u8` 同一個資料夾 |
| 第 5 步 `No space left on device` | EC2 磁碟不是 30 GB；`df -h /` 看一下，清掉 `/var/tmp/cloudtube` |

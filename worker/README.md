# CloudTube 轉檔 Worker（組員 C）

設計說明見 [`docs/design.md`](docs/design.md)；Lab 上的端到端測試步驟見 [`docs/lab-test-guide.md`](docs/lab-test-guide.md)，自動擴展與儀表板實測見 [`docs/autoscaling-guide.md`](docs/autoscaling-guide.md)，給 A 的交接見 [`docs/infra-handoff.md`](docs/infra-handoff.md)；和其他模組的介面以 [`../docs/contracts.md`](../docs/contracts.md) 為準。

## 流程

```
S3 uploads/{video_id}/source ──事件──▶ cloudtube-split ──▶ split.py ──N 則──▶ cloudtube-transcode ──▶ transcode.py
                                                                                       │ 最後一段
                                                                                       ▼
                                                        videos/{video_id}/master.m3u8 ◀── finalize.py
```

| 檔案 | 內容 |
|---|---|
| `__main__.py` | 進入點：`python -m worker`（contracts.md 第 7 節） |
| `worker_main.py` | 主程式：拉佇列（切割優先）、心跳、縮減保護、成功才刪訊息 |
| `split.py` / `transcode.py` / `finalize.py` | 切割 / 分段轉檔與完成計數 / 收尾 |
| `ffmpeg_cmd.py` / `playlist.py` | ffmpeg 指令、播放清單（純函式，有單元測試） |
| `dlq_sweeper.py` / `metrics.py` | DLQ 清掃、CloudWatch 自訂指標 |
| `local_pipeline.py` | 不用 AWS，在本機跑一次完整轉檔 |
| `tools/player.html` | hls.js 測試播放器（畫質切換、跳到段落交界） |
| `dev/` | 在自己的 Learner Lab 建立 / 刪除開發用資源、開發用 ASG（`autoscale-dev.yaml`）、負載測試（`load-test.sh`） |
| `deploy/` | systemd 服務（參考用，正式版在 `infra/systemd/`）、儀表板與警報（`monitoring.yaml`） |

## 本機測試（不需要 AWS）

在 repo 根目錄：

```bash
uv sync --all-groups
uv run ruff check . && uv run ruff format --check .
uv run pytest
```

`tests/test_templates.py` 檢查 CloudFormation 範本裡的指標名稱和 Worker 實際送出的一致、擴展政策符合 SPEC ASG-04。

端到端測試（`tests/test_e2e_moto.py`）用 moto 模擬 S3 / SQS / DynamoDB，真的跑 ffmpeg（沒裝 ffmpeg 會自動跳過），涵蓋：
- 正常流程，含 S3 TestEvent、重複送達的分段任務、段落交界時間戳連續
- 壞檔重試 3 次後標記 FAILED、進 DLQ
- Worker 掛掉時由 DLQ 清掃標記失敗（DLQ 從 RedrivePolicy 自動找到）；暫存空間不足時切割前就標記失敗
- iPhone 直拍 HEVC 10-bit mov、沒有聲音的影片
- DynamoDB 沒有項目（Web 沒建或已刪除）就略過；轉檔途中影片被刪除

本機轉一部影片看結果：

```bash
uv run python worker/local_pipeline.py input.mp4 out/ 30
```

再用 `worker/tools/player.html` 開 `out/hls/master.m3u8`（要從 http 伺服器開，例如 `python3 -m http.server`）。

## 在 EC2 上執行

1. 程式碼放 `/opt/cloudtube`，環境變數放 `/etc/cloudtube.env`（contracts.md 第 7 節；開發時 `worker/dev/dev-setup.sh` 會產生）。
2. 安裝：`sudo dnf install -y ffmpeg`（或靜態版），然後在 `/opt/cloudtube` 執行 `uv sync --frozen --no-default-groups --group worker`。
3. 前景執行（開發時看 log 最方便）：
   ```bash
   cd /opt/cloudtube && set -a && . /etc/cloudtube.env && set +a && .venv/bin/python -m worker
   ```
4. 用 systemd 常駐（做 AMI 前；服務以系統使用者 `cloudtube` 執行，要先 `sudo useradd --system --no-create-home --shell /sbin/nologin cloudtube`）：
   ```bash
   sudo cp worker/deploy/cloudtube-worker.service /etc/systemd/system/ && sudo systemctl daemon-reload && sudo systemctl enable --now cloudtube-worker
   ```
   ```bash
   sudo journalctl -u cloudtube-worker -f
   ```

## 環境變數

前 7 個是 contracts.md 第 7 節的共用變數；其餘是 Worker 內部參數，都有預設值。

| 變數 | 必填 | 預設 | 說明 |
|---|---|---|---|
| `RAW_BUCKET`、`HLS_BUCKET` | ✔ | | 原始檔 / HLS 輸出 bucket |
| `VIDEOS_TABLE` | ✔ | | DynamoDB 表名（PK `video_id`） |
| `SPLIT_QUEUE_URL`、`TRANSCODE_QUEUE_URL` | ✔ | | 兩個佇列 |
| `AWS_REGION` | | `us-east-1` | |
| `CHUNK_SECONDS` | | `120` | 每段秒數；demo 建議 `30` |
| `SPLIT_DLQ_URL`、`TRANSCODE_DLQ_URL` | | 空（自動找） | 兩個 DLQ；沒設時從主佇列的 RedrivePolicy 找 |
| `MAX_RECEIVE` | | `3` | 要和佇列的 `maxReceiveCount` 一致 |
| `RETRY_DELAY_SECONDS` | | `30` | 失敗後多久重試 |
| `HEARTBEAT_SECONDS` / `HEARTBEAT_EXTEND_TO` | | `60` / `300` | 心跳間隔 / 每次延長成幾秒 |
| `X264_PRESET` | | `veryfast` | 要更快改 `superfast` |
| `ENABLE_METRICS` | | `1` | CloudWatch 自訂指標 |
| `ENABLE_SCALE_IN_PROTECTION` | | `1` | 不在 ASG 裡會自動停用 |
| `TMP_ROOT` | | `/tmp/cloudtube` | 暫存，要放得下約 2 倍原始檔；AL2023 的 `/tmp` 是記憶體，建議 `/var/tmp/cloudtube`（contract-proposals P7）。空間不夠時切割前就標 FAILED |

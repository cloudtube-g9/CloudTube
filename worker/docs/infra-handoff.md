# 給組員 A：Worker ASG 與監控的交接（組員 C，第 2 週）

對應 `infra/SPEC.md` v0.5 的 ASG-03～05、DEP-02～05。這裡列 C 這邊已經準備好、或需要 A 決定的事。實測步驟與數字在 [`autoscaling-guide.md`](autoscaling-guide.md)。

## 1. ASG-04.4 目標值：建議 **2**

| 依據 | 數字（c5.large，veryfast，360p/720p/1080p 一次輸出） |
|---|---|
| 120 秒一段（正式 `CHUNK_SECONDS=120`） | 206 秒／段，約 1.7 倍片長，2 顆 vCPU 全滿 |
| 30 秒一段（demo） | 約 53 秒／段 |
| 一台一次只做一段 | Worker 設計如此（CPU 已滿，同時做兩段不會比較快） |

目標值 2 的意思是「新排進來的一段最多等約 2 輪就輪到」：正式設定最多等約 7 分鐘，demo 約 2 分鐘。60 分鐘影片 30 段時 30 ÷ 2 = 15 台，會被 Max 6 截住，6 台全開。

政策寫法請照 SPEC ASG-04.1～04.3（`m1 / m2`）；[`../dev/autoscale-dev.yaml`](../dev/autoscale-dev.yaml) 的 `WorkerScalingPolicy` 就是照這個寫的，可直接複製，只要把 `${Prefix}` 換成 `cloudtube`、ASG 換成 `!Ref` 你的 Worker ASG。`worker/tests/test_templates.py` 會檢查這段和 SPEC 一致。

其他建議：

- **`EstimatedInstanceWarmup`：180 秒**。正式機器開機時 boot.sh 還要抓 release、`uv sync`、寫 env 檔（DEP-04）才啟動 Worker，比 C 的 dev AMI（程式已預裝）慢。dev AMI 實測從 Launching 到接工作只要 18 秒（見下表）；A 的 boot.sh 完成後請量一次「Launching → `Worker 開始`」，實際值加 1 分鐘當暖機時間即可。

**12/13 C 在 dev Lab 的實測**（`autoscale-dev.yaml`，c5.large，目標值 2、上限 6，`CHUNK_SECONDS=30`；6 支影片同時送出，每支 4 段、原片 720p 只轉 360p/720p 兩種畫質）：

| 時間（UTC） | 事件 | 距送出 |
|---|---|---|
| 12:49:35 | `load-test.sh` 送出 6 支影片 | 0 |
| 12:54:37 | `AlarmHigh` 觸發，Desired 1 → 6（排隊數 ÷ 2 超過上限，直接開到 6） | 5:02 |
| 12:54:49 | 5 台新機器 Launching | 5:14 |
| 12:55:06 | 新機器 `Worker 開始`（開機到程式啟動 17 秒） | 5:31 |
| 12:55:07 | 新機器領到第一段 | 5:32 |
| 約 12:56:40 | 6 支全部 READY（端到端最長約 397 秒） | 約 7:05 |
| 13:11:38 | `AlarmLow` 觸發，Desired 6 → 5，之後一次縮 1 台 | 22:03（佇列清空後約 15 分鐘） |
| 13:17:01 | 縮回 1 台（6 → 1 共約 5 分鐘，約每分鐘縮 1 台） | 27:26（佇列清空後約 20.5 分鐘） |

- 每段轉檔時間（儀表板）：平均 26.7 秒、p95 28.2 秒（兩種畫質）；三種畫質時約 53 秒（第 1 週實測）。
- **擴展反應約 5 分鐘**，主要是 SQS 指標每分鐘一筆、目標追蹤要連續多筆超標才觸發；機器本身開機很快。ASG-04.5「10 分鐘內增加」可通過，ASG-04.6「20 分鐘內縮回」要看縮減的步數：實測佇列清空後約 15 分鐘開始縮、約 20.5 分鐘回到 1 台，**剛好卡在 20 分鐘的邊界**，建議把驗收條件放寬為 30 分鐘。
- 這次總共 24 段，1 台在擴展觸發前已做掉約 10 段，所以 6 台只再用約 1.5 分鐘就做完。**工作量小時擴展幫助有限，排隊越長效果越明顯**；60 分鐘影片 30 段（每段 206 秒）時，1 台要約 103 分鐘，6 台約 5 分鐘反應 + 18 分鐘。
- **ASG-04.5 驗收不要用假訊息**。Worker 收到 DynamoDB 沒有項目的分段任務會直接略過並刪除訊息（contract-proposals P5），20 則假訊息幾秒內就被 1 台吃完，看不到擴展。請改用 [`../dev/load-test.sh`](../dev/load-test.sh) 送真影片（`PREFIX=cloudtube COUNT=6 bash load-test.sh`，6 支 3 分鐘影片在 `CHUNK_SECONDS=120` 下約 12 段，30 秒時約 42 段）。

## 2. 縮減保護需要的權限

Worker 領到任務時呼叫 `autoscaling:SetInstanceProtection`（`ProtectedFromScaleIn=True`），做完改回 `False`，ASG 縮減時就不會關掉正在轉檔的機器。另外開機時會呼叫 `autoscaling:DescribeAutoScalingInstances`，並用 IMDSv2 取得 instance ID（DEP-02 已要求 IMDSv2，相容）。

- `LabInstanceProfile` 沒有這些權限時，Worker 會記一行 log 後自動停用縮減保護，其他功能照常（只是縮減時偶爾會有一段要等可見逾時後由別台重做）。
- **12/13 實測：LabRole 有這兩個權限**。ASG 機器的 log 出現 `縮減保護啟用：cloudtube-dev-worker-asg / i-...`（`DescribeAutoScalingInstances` 成功），之後每次領任務都沒有出現「沒有 SetInstanceProtection 權限」的警告（`SetInstanceProtection` 成功）。縮減時被關掉的機器（13:11:49 的 `i-0df67f76eacdb1c04`）是閒置的。
- 不想要這個功能：env 檔加 `ENABLE_SCALE_IN_PROTECTION=0`。

## 3. 暫存空間：請在 env 檔加 `TMP_ROOT=/var/tmp/cloudtube`

AL2023 的 `/tmp` 是 tmpfs，c5.large 只有約 1.9 GB（contract-proposals P7）。切割時要同時放原始檔和所有分段，大約是原始檔的 2 倍，超過約 800 MB 的影片會失敗。根磁碟是 20 GB（DEP-02.6），扣掉系統和程式約有 15 GB 可用。

- **建議**：DEP-03 的 env 檔加一行 `TMP_ROOT=/var/tmp/cloudtube`（`cloudtube` 使用者對 `/var/tmp` 本來就能寫，systemd 不用改）。
- 這週 Worker 已加上保護：切割前先比對影片大小和剩餘空間，不夠就標 `FAILED`，`error` 寫「暫存空間不足：影片 X GB 需要約 Y GB，TMP_ROOT=... 只剩 Z GB」，不會切到一半才失敗；啟動時 log 也會印出暫存資料夾剩多少空間。
- 20 GB 磁碟能處理的影片最大約 7 GB；contracts 上傳上限 5 GB，夠用。

## 4. DLQ：env 檔**不用**加變數

之前提議的 `SPLIT_DLQ_URL`、`TRANSCODE_DLQ_URL`（contract-proposals P6）已經不需要。Worker 啟動時從兩個主佇列的 `RedrivePolicy`（SQS-01.3、01.4）自動找到 DLQ，所以 DEP-03.2 的變數清單維持原樣，也符合 DEP-03.7「每個值都不是空字串」。需要 `sqs:GetQueueAttributes` 和 `sqs:GetQueueUrl`，LabRole 有。

## 5. systemd（DEP-05）

`infra/systemd/cloudtube-worker.service` 由 A 負責。C 的 [`../deploy/cloudtube-worker.service`](../deploy/cloudtube-worker.service) 可當參考，已在 dev 機器上以 `cloudtube` 使用者跑過；有兩點建議帶過去：

- `ExecStart=/opt/cloudtube/.venv/bin/python -u -m worker`：`-u` 讓 log 立刻出現在 journal。
- `KillSignal=SIGTERM`、`TimeoutStopSec=90`：收到停止訊號時 Worker 會停止領新任務、做完手上這段的收尾；來不及的話訊息會在可見逾時後由別台重做，結果仍正確。

A 的版本合併後，C 這份會刪掉，避免兩份不一致。

## 6. 監控：[`../deploy/monitoring.yaml`](../deploy/monitoring.yaml)

SPEC 沒有列儀表板與警報，由 C 提供。內容：

- 儀表板 `cloudtube-transcode`：排隊數 vs Worker 台數、BacklogPerWorker 與目標線、轉檔進度、每段轉檔時間（平均與 p95）、端到端時間、錯誤率、DLQ 訊息數、Worker CPU、警報狀態。
- 警報 `cloudtube-split-dlq-not-empty`、`cloudtube-transcode-dlq-not-empty`（DLQ ≥ 1）、`cloudtube-transcode-error-rate`（錯誤率 > 10% 連續 5 分鐘）。可選 `AlarmEmail` 參數接 SNS 寄信，預設不寄。
- 不建 IAM 資源，`cfn-lint` 通過。

兩種用法，請 A 選：

1. **（建議）獨立 stack `cloudtube-monitoring`**，在 compute 之後部署：`Prefix=cloudtube`、`WorkerAsgName=cloudtube-worker-asg`。它只用名稱指向佇列和 ASG，不建任何 network/data/compute 的資源，所以不違反 GEN-03.1「每個資源只出現在一個範本」；SPEC 的 stack 劃分表加一列即可。
2. 併進 `compute.yaml`：把 `Resources` 底下 5 個資源（`AlarmTopic` 不要的話 4 個）和 `Conditions` 複製過去，`${WorkerAsgName}` 改成 `${WorkerAsg}`（`!Sub` 會帶入 ASG 名稱），`${Prefix}` 改成 `cloudtube`。

## 7. `CHUNK_SECONDS`

DEP-03.5 規定 120，正式環境照這個。demo 想在幾分鐘內看到擴展，建議 demo 前把 stack 參數或 env 檔暫時改成 30（同一支影片段數變 4 倍，排隊數衝得比較高）。這是 C 的建議，要不要做由全組決定。

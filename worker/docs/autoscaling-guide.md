# Worker ASG 自動擴展與儀表板：Lab 實測步驟（組員 C）

正式的 Worker ASG、Launch Template 和擴展政策由 A 寫進 `infra/templates/compute.yaml`（SPEC ASG-03～05）。這份是 C 在**自己的 Learner Lab** 用開發資源（`cloudtube-dev-*`）先實測，量出目標值與暖機時間交給 A（見 [`infra-handoff.md`](infra-handoff.md)）。

| 檔案 | 內容 |
|---|---|
| [`../dev/autoscale-dev.yaml`](../dev/autoscale-dev.yaml) | 開發用 Launch Template + `cloudtube-dev-worker-asg` + 目標追蹤政策（寫法和 SPEC ASG-04 相同） |
| [`../deploy/monitoring.yaml`](../deploy/monitoring.yaml) | 儀表板 `{Prefix}-transcode` 與 3 個警報；正式環境由 A 併進 `compute.yaml` 或獨立部署 |
| [`../dev/load-test.sh`](../dev/load-test.sh) | 在 CloudShell 一次丟 N 支影片進 pipeline |

```
dev EC2 ──做成 AMI──▶ cloudtube-dev-worker-asg（1～6 台）
                              ▲ 目標追蹤：transcode 排隊數 ÷ InService 台數 = 2
CloudShell load-test.sh ──▶ uploads/{vid}/source ──▶ split ──▶ transcode 佇列堆積
                                                                  │
                         CloudWatch 儀表板 cloudtube-dev-transcode ◀┘
```

前提：[`lab-test-guide.md`](lab-test-guide.md) 的單台流程已經跑通（開發資源都在、`incoming/test2.mp4` 已上傳、dev EC2 上程式是這個分支的版本）。

全程約 1 小時；最多會同時開 6 台 c5.large，**做完一定要做第 7 步清理**。

---

## 1. dev EC2：改成 systemd 常駐（做 AMI 前，只要做一次）

AMI 開機後要自己啟動 Worker，而且照約定以系統使用者 `cloudtube` 執行。原本 uv 和 Python 裝在 `ec2-user` 的家目錄，`cloudtube` 讀不到，所以要搬到 `/usr/local/bin` 與 `/opt/uv/python`（和 A 的 AMI 相同位置）。

在 EC2（Instance Connect）先停掉前景的 Worker（`Ctrl+C`），然後：

1. 把 uv 放到共用位置、建立 `cloudtube` 使用者：

   ```bash
   [ "$(command -v uv)" = /usr/local/bin/uv ] || sudo install -m 755 "$(command -v uv)" /usr/local/bin/uv; id cloudtube || sudo useradd --system --no-create-home --shell /sbin/nologin cloudtube
   ```

2. 用共用位置的 Python 重建虛擬環境：

   ```bash
   sudo mkdir -p /opt/uv && sudo chown -R "$(whoami)" /opt/uv /opt/cloudtube && cd /opt/cloudtube && rm -rf .venv && UV_PYTHON_INSTALL_DIR=/opt/uv/python uv sync --frozen --no-default-groups --group worker
   ```

3. 確認 `cloudtube` 使用者跑得起來（印出 `ok`）：

   ```bash
   sudo -u cloudtube /opt/cloudtube/.venv/bin/python -c "import boto3; print('ok')"
   ```

4. 設定檔：暫存改放磁碟、每段 30 秒，權限照 SPEC DEP-03.1：

   ```bash
   sudo sed -i '/^TMP_ROOT=/d;/^CHUNK_SECONDS=/d' /etc/cloudtube.env && printf 'TMP_ROOT=/var/tmp/cloudtube\nCHUNK_SECONDS=30\n' | sudo tee -a /etc/cloudtube.env && sudo chmod 600 /etc/cloudtube.env
   ```

   暫存資料夾給 `cloudtube` 使用者（之前用別的使用者跑過 Worker 的話，舊資料夾會讓 `cloudtube` 寫不進去）：

   ```bash
   sudo rm -rf /var/tmp/cloudtube && sudo install -d -o cloudtube -g cloudtube /var/tmp/cloudtube
   ```

5. 安裝並啟動服務：

   ```bash
   sudo cp /opt/cloudtube/worker/deploy/cloudtube-worker.service /etc/systemd/system/ && sudo systemctl daemon-reload && sudo systemctl enable --now cloudtube-worker
   ```

6. 看 log：

   ```bash
   sudo journalctl -u cloudtube-worker -n 20 --no-pager
   ```

   應該看到：
   - `Worker 開始：split=... transcode=...`
   - `暫存資料夾 /var/tmp/cloudtube 剩餘 1x.x GB`
   - `DLQ 清掃：split=...cloudtube-dev-split-dlq, transcode=...cloudtube-dev-transcode-dlq`（DLQ 網址是從佇列的 RedrivePolicy 自動找到的，env 檔不用寫）
   - `這台不在 Auto Scaling Group 裡，不使用縮減保護`：dev EC2 不在 ASG 裡，正常。

   用 lab-test-guide 第 3 步傳一支影片，確認 systemd 版本也能轉到 READY。

## 2. 做 AMI

1. EC2 主控台 → 選 `cloudtube-dev-worker` → **Actions → Image and templates → Create image**。
2. Image name：`cloudtube-dev-worker-1213`（日期自己改），其他預設 → **Create image**。機器會重新開機一次。
3. 左邊 **AMIs**，等狀態變 `Available`（約 3～5 分鐘），記下 **AMI ID**（`ami-...`）。
4. 這台 dev EC2 **Instance state → Stop**。之後只讓 ASG 的機器接工作，台數才看得準。

> 程式有更新時：開 dev EC2 → 照 lab-test-guide 附錄 B 更新程式（`.venv` 要照第 1 步第 2 點重建）→ 重做 AMI → CloudFormation 更新 stack 的 `AmiId` 參數。

## 3. 部署 ASG（CloudFormation）

先記下兩樣東西：

- **子網路**：VPC 主控台 → Subnets，default VPC 裡 `us-east-1a` 和 `us-east-1b` 的兩個 Subnet ID（避開 `us-east-1e`，那區常沒有 c5）。
- **安全群組**：dev EC2 的 Security 分頁上的 Security group ID。

然後：

1. GitHub 下載這個分支的 ZIP，解開後找到 `worker/dev/autoscale-dev.yaml`。
2. CloudFormation → **Create stack → With new resources** → **Upload a template file** → 選 `autoscale-dev.yaml` → Next。
3. Stack name `cloudtube-dev-worker`；參數：
   - `AmiId`：第 2 步的 AMI ID
   - `SubnetIds`：勾兩個子網路
   - `SecurityGroupId`：dev EC2 的安全群組
   - `RootVolumeGb`：dev EC2 根磁碟的大小（EC2 → 那台 → Storage 分頁，預設 30）。不能比 AMI 的快照小
   - 其他維持預設（`MaxSize` 6、`TargetValue` 2、`WarmupSeconds` 120）
4. Next → Next → **Submit**，等 `CREATE_COMPLETE`（約 2 分鐘）。

> 失敗訊息是 `ServiceLinkedRoleFailure`（帳號第一次用 Auto Scaling 時偶爾會發生）：刪掉這個 stack 再建一次即可。
> 失敗訊息提到 instance 數量上限：把 `MaxSize` 改成 4 重來，並在交接文件記下上限（SPEC ASG-03.6 待確認）。

確認：EC2 → **Auto Scaling Groups** → `cloudtube-dev-worker-asg`，Desired 1、Instances 1 台 InService。點進那台 EC2 用 Instance Connect 看 `sudo journalctl -u cloudtube-worker -b --no-pager | head -20`（`-b` 只看這次開機；AMI 會連 dev EC2 的舊 log 一起複製過來，不加的話最前面是舊機器的 log），這次應該看到 `縮減保護啟用：cloudtube-dev-worker-asg / i-...`。

## 4. 部署儀表板與警報

**4-1 先清空 split DLQ**：之前失敗過的訊息還在 DLQ 裡的話，警報一建好就會變紅。SQS 主控台 → `cloudtube-dev-split-dlq` → 右上 **Purge** → 輸入 `purge` 確認。`cloudtube-dev-transcode-dlq` 的 Messages available 不是 0 的話也一樣清。

**4-2 下載範本**：GitHub → amy1260/Cloudtest → 分支 `worker/autoscaling-dashboard` → `worker/deploy/monitoring.yaml` → 檔案右上角 **Download raw file**。

**4-3 建立 stack**（CloudFormation 主控台 → **Stacks** → **Create stack ▾** → **With new resources (standard)**）：

| 頁面 | 要做的事 |
|---|---|
| Step 1 Create stack | **Choose an existing template** → **Upload a template file** → **Choose file** 選 `monitoring.yaml` → Next |
| Step 2 Specify stack details | Stack name 填 `cloudtube-dev-monitoring`，參數見下表 → Next |
| Step 3 Configure stack options | 全部維持預設，拉到最下面 → Next（這個範本沒有 IAM 資源，不會出現要勾選的確認框） |
| Step 4 Review and create | 拉到最下面 → **Submit** |

| 參數 | 填什麼 | |
|---|---|---|
| `AlarmEmail` | 留空；想收警報信才填自己的信箱 | |
| `MetricsNamespace` | 維持 `CloudTube/Transcode` | |
| `Prefix` | **改成 `cloudtube-dev`** | 預設是正式環境的 `cloudtube`，沒改的話圖表會指到不存在的佇列，全部空白 |
| `TargetValue` | 維持 `2` | 和 ASG stack 的 `TargetValue` 相同 |
| `WorkerAsgName` | **改成 `cloudtube-dev-worker-asg`** | 同上 |

**4-4 等完成**：停在這個 stack 的 **Events** 分頁，約 1 分鐘後最上面出現 `cloudtube-dev-monitoring  CREATE_COMPLETE`（按右上的重新整理）。有填 `AlarmEmail` 的話，信箱會收到 `AWS Notification - Subscription Confirmation`，點 **Confirm subscription**。

**4-5 打開儀表板**：**Outputs** 分頁 → `DashboardUrl` 那列的網址點下去（會開新分頁）。也可以從 CloudWatch 主控台 → 左邊 **Dashboards** → `cloudtube-dev-transcode` 進去。

**4-6 設定顯示**（都在儀表板右上角）：

- 時間範圍：點 **1h**。
- 自動重新整理：重新整理按鈕（圓形箭頭）旁邊的 **▾** → 打開自動重新整理，間隔選 **10 seconds**。
- 時區（建議）：時間範圍的 **Custom ▾** 裡把 **Local timezone** 改成 **UTC**，和 Worker 的 log、`load-test.sh` 的檔名一致，量時間比較不會算錯。
- 改這些設定後畫面可能提示 **Save**：不用存，下次打開再設一次即可（儀表板由 CloudFormation 管理，在主控台改的內容下次更新 stack 會被蓋掉）。

**4-7 現在應該看到的樣子**（還沒送影片）：

| 圖表 | 現在 |
|---|---|
| 排隊數 vs Worker 台數 | 排隊數都是 0；右軸 Worker 台數、期望台數都是 1 |
| 每台平均排隊數 | 0，上面有一條「目標值」2 的橫線 |
| 轉檔進度、每段轉檔時間、端到端時間、錯誤率 | `No data`：Worker 還沒送出指標，轉完第一支影片後才會出現，正常 |
| DLQ 訊息數 | 0 |
| Worker CPU | 一條線，閒置時很低 |
| 警報 | 3 個警報。剛建好可能是灰色 `Insufficient data`，幾分鐘內變綠色 `OK` |

排隊數或 Worker 台數的圖完全沒有線：多半是 `Prefix` 或 `WorkerAsgName` 填錯。到 stack 的 **Parameters** 分頁核對，錯了就按 **Update** → **Use existing template** → 改參數 → Submit。

## 5. 負載測試

在 CloudShell：

1. 拿到腳本（ZIP 傳到 S3 的 `code/` 了的話直接取，或在 CloudShell 右上 **Actions → Upload file** 上傳 `worker/dev/load-test.sh`）。
2. 一次送 6 支影片（段數 = 片長 ÷ 30 秒，無條件進位；12/13 實測用的影片每支 4 段，共 24 段）：

   > 擴展要約 5 分鐘才觸發（見下表），這段時間 1 台能先做掉約 10 段。想讓擴展的效果明顯（報告、demo），總段數最好 60 段以上：用更長的影片，或加大 `COUNT`。

   ```bash
   COUNT=6 SRC=incoming/test2.mp4 bash load-test.sh
   ```

3. 隨時查進度（檔名照上一步印出來的）：

   ```bash
   STATUS=load-test-20261213T101500Z.txt bash load-test.sh
   ```

### 預期看到的（記錄時間點，寫進報告）

| 約幾分鐘 | 儀表板 | ASG / EC2 |
|---|---|---|
12/13 實測的時間（6 支 × 4 段，每段約 27 秒）列在括號裡：

| 約幾分鐘 | 儀表板 | ASG / EC2 |
|---|---|---|
| 0～1 | split 排隊數 6 → 0；transcode 排隊數衝高；BacklogPerWorker 遠高於目標線 2 | 1 台 |
| 約 5（5:02） | 擴展警報（`TargetTracking-...-AlarmHigh`）觸發 | Desired 變 6（排隊數 ÷ 2 超過上限，被截在 6），Activity 出現 Launching |
| 約 5.5（5:32） | 新機器開機約 20 秒就開始接工作，`ChunksCompleted` 每分鐘明顯變多 | 6 台 InService |
| 約 7（7:02） | transcode 排隊數、處理中都降到 0；`VideosReady` 共 6 | |
| 佇列清空後約 15（22:03） | 縮減警報（`AlarmLow`）觸發 | 一次少 1 台，逐步縮回 1 台 |

要截圖的畫面：
- 儀表板第一列兩張圖（排隊數 vs 台數、BacklogPerWorker）。
- ASG 的 **Activity** 分頁（擴展與縮減的時間）。
- 縮減時 ASG **Instance management** 分頁的 `Protected from scale in` 欄：正在轉檔的機器是 `Protected`，所以只有閒著的機器會被關。

### 記錄這些數字（交給 A、寫報告）

- 從送出影片到 Desired 變大花了幾分鐘？到新機器開始接工作又花幾分鐘？（看 ASG Activity 和新機器 `sudo journalctl -u cloudtube-worker -b --no-pager | head -20` 的時間；一定要加 `-b`）
- `ChunkTranscodeSeconds` 平均與 p95（30 秒段：3 種畫質約 53 秒；原片只有 720p、只轉 2 種畫質時約 27 秒）。
- 6 支影片全部 READY 的時間，和 1 台時（總段數 × 每段秒數）比較。
- 縮減有沒有關掉正在轉檔的機器（應該沒有：任何影片都不該出現 `ChunkTranscodeSeconds` 異常長或重做）。

## 6. 測警報（可選）

照 lab-test-guide 第 6 步丟一個壞檔。3 次失敗後訊息進 DLQ，1 分鐘內 `cloudtube-dev-split-dlq-not-empty` 變成 **In alarm**，儀表板最下面的警報列變紅。看完到 SQS 主控台把 DLQ **Purge**，警報幾分鐘後回到 OK。

## 7. 清理（一定要做）

1. CloudFormation 刪除 `cloudtube-dev-worker`（ASG 的機器會一起關掉）和 `cloudtube-dev-monitoring`。
2. EC2 → **AMIs** → 選 `cloudtube-dev-worker-...` → **Actions → Deregister AMI**。
3. EC2 → **Snapshots** → 刪掉那個 AMI 的快照（Description 會寫 AMI ID）。
4. dev EC2 不用時保持 Stopped。

## 常見問題

| 症狀 | 原因 / 解法 |
|---|---|
| ASG 一直 1 台，BacklogPerWorker 圖沒有線 | 指標要 1～2 分鐘才出現；還是沒有的話確認 ASG 的 **Monitoring** 分頁有開 group metrics（範本已設 `MetricsCollection`） |
| 新機器的 log 裡是 dev EC2 的主機名稱和舊時間 | AMI 複製了 dev EC2 的舊 log；`journalctl` 加 `-b` 只看這次開機 |
| 新機器 `journalctl` 看到 `Permission denied` 讀 Python | 做 AMI 前沒照第 1 步第 2 點用 `/opt/uv/python` 重建 `.venv` |
| ASG 建立失敗：`Volume of size 20GB is smaller than snapshot ..., expect size >= 30GB` | `RootVolumeGb` 比 AMI 快照小；刪掉失敗的 stack，用新版範本並把 `RootVolumeGb` 設成錯誤訊息要求的大小 |
| log 出現 `Permission denied: '/var/tmp/cloudtube/...'` 或 `暫存資料夾 ... 無法寫入` | 資料夾是別的使用者建的，照第 1 步第 4 點重建後 `sudo systemctl restart cloudtube-worker` |
| 新機器 log 說暫存空間不足 | `/etc/cloudtube.env` 沒有 `TMP_ROOT=/var/tmp/cloudtube`，用的還是記憶體裡的 `/tmp` |
| 很久都沒擴展 | 佇列閒置超過 6 小時後 SQS 指標會延遲；先送 1 支影片暖身，10 分鐘後再做負載測試 |
| 縮減時看到影片的某段重做 | 縮減保護沒生效，看那台的 log 是否有「沒有 SetInstanceProtection 權限」，記下來交給 A |

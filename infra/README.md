# CloudTube infra

所有指令都在 repo 根目錄執行。區域固定為 us-east-1。需求與驗收細節見 `SPEC.md`。

## 架構

![CloudTube 架構](architecture.svg)

上傳時，影片進 raw bucket，S3 通知 split queue，Worker 把影片切成小段放進 transcode queue，多台 Worker 平行轉檔，結果寫進 hls bucket。看影片時，Web 的 nginx 從 hls bucket 讀取並快取。Web 和 Worker 都會讀寫 DynamoDB 的影片資料，登入由 Cognito 處理。

### cloudtube-network

VPC 分成兩個 AZ，各有 public 和 private 子網路。ALB、NAT 和 Bastion 在 public，Web 和 Worker 在 private。機器透過 NAT 連外網，透過 VPC Endpoint 存取 S3 和 DynamoDB，不經過 NAT。

### cloudtube-data

存放資料的服務：兩個 S3 bucket、DynamoDB 影片表、兩個 SQS queue（各有一個 DLQ）、Cognito 使用者池。這些資源和機器無關，重新部署 compute 不會影響它們。

### cloudtube-compute

Web 和 Worker 兩個 ASG，加上 HTTPS listener。Web 依 CPU 擴展（目標 50%），Worker 依每台平均排隊數擴展（目標 2）。新機器開機時下載程式並執行 `infra/boot.sh`，完成後才算上線。換版時一台一台替換，網站不會中斷。

### cloudtube-monitoring

組員 C 的 CloudWatch 儀表板 `cloudtube-transcode`（排隊數與 Worker 台數、每段轉檔時間、DLQ、錯誤率）和 3 個警報，範本在 `worker/deploy/monitoring.yaml`。在 compute 之後部署，只用名稱指向佇列和 Worker ASG。

### Stack 以外的資源

| 資源 | 用途 | 誰建立 |
|---|---|---|
| artifacts bucket | `cloudtube-artifacts-<帳號ID>`，存放程式版本 `releases/<commit>.tar.gz`，新機器開機時從這裡下載程式 | `deploy.sh` |
| AMI | `cloudtube-base-*`，預先裝好 nginx、ffmpeg、Python 套件，開機只需設定和啟動服務 | `build-ami.sh`，由 `deploy.sh` 在找不到時呼叫 |
| 憑證 | ACM 裡的自簽憑證，綁 ALB 網址 | `deploy.sh` |

這些不屬於任何 stack，所以平常的 `teardown.sh` 只刪憑證，artifacts bucket 和 AMI 會保留，下次部署可以直接沿用。

## 使用方式

### 開始之前

在 Learner Lab 按 **Start Lab**，打開 **AWS Details**，把憑證貼到 `~/.aws/credentials`。憑證每次 Lab session 結束就會失效，腳本會提示你更新。

### 部署整套環境

```bash
infra/scripts/deploy.sh
CHUNK_SECONDS=30 infra/scripts/deploy.sh   # 改成 30 秒一段（預設 120）
```

依序建立或更新 network、data、compute、monitoring 四個 stack，從空帳號約 10 分鐘（已有 AMI 時約 7 分鐘）。完成時會印出網址，例如 `https://cloudtube-alb-xxxx.us-east-1.elb.amazonaws.com/`。憑證是自簽的，瀏覽器第一次會出現警告，按繼續前往即可。

- 預設使用最新的 `cloudtube-base-*` AMI 和本機目前 HEAD 的程式。帳號裡還沒有 AMI 時會先自動建一個，HEAD 還沒上傳時會先打包，所以要先 commit。全新帳號第一次會比較久。
- 要指定版本：`deploy.sh ami-xxxx releases/abc1234.tar.gz`
- 30 秒一段：影片切得更細，進度條走得比較順，排隊數也衝得更高，容易看到 Worker 擴展。之後不帶這個變數會沿用 30，要改回請帶 `CHUNK_SECONDS=120`。
- 可以重複執行，沒有變動的 stack 會直接跳過。

### 更新程式

```bash
git commit ...
infra/scripts/deploy.sh
```

和部署整套環境是同一個指令。`deploy.sh` 打包 HEAD 並上傳，範本有改也一起套用，Web 和 Worker 一台一台換成新版，網站不會中斷。新版開機失敗會自動退回舊版。

### 本機開發（B、C 用）

```bash
infra/scripts/env-local.sh    # 已有 .env 時要加 --force
```

讀取 data stack 的輸出，產生 repo 根目錄的 `.env`，本機程式就能連到雲端的 S3、DynamoDB、SQS。`.env` 不會進 git。

### 關閉環境

```bash
infra/scripts/teardown.sh         # 平常用這個
infra/scripts/teardown.sh --all   # 學期結束，完全清空（連 artifacts bucket 和 AMI 一起刪）
```

要輸入帳號 ID 確認。會刪除四個 stack、所有上傳的影片和憑證。不加 `--all` 時保留 artifacts bucket 和 AMI，下次部署不用重新打包、重建 AMI。**不用時記得關**，NAT 和 ALB 開著就會計費。

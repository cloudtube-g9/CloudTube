# 實驗（組員 D）

提案第 5 節的實驗一、二。實驗環境不用平台的任何資源（見 [docs/contracts.md](../docs/contracts.md)），
影片正本放在 us-east-1 的實驗專用 bucket，nginx 快取與壓測機放在 us-west-2。
依 [docs/decisions.md](../docs/decisions.md) D2，Learner Lab 不能用 CloudFront，實驗一只比較 S3 和 nginx 快取。

## 檔案

| 檔案 | 用途 | 在哪裡跑 |
|---|---|---|
| `exp_common.py` | 共用數值（50 部、6 秒一段、看 10 段、Zipf α = 0.8）、S3 key、選片 | — |
| `gen_videos.py` | 產生 50 部測試影片（5 分鐘、720p、3 Mbps CBR、6 秒一段的 HLS）並上傳 | 壓測機 |
| `setup_bucket.sh` | 建實驗 bucket，bucket policy 只讓指定 IP 讀取 | CloudShell（us-east-1） |
| `nginx/install.sh` | 把 EC2 裝成快取節點：nginx 設定、自簽憑證、管理指令、流量紀錄 | nginx 機器 |
| `nginx/exp.conf` | nginx 快取設定（LRU、回源重用連線、`X-Cache-Status` 標頭） | nginx 機器 |
| `nginx/set-cache.sh` | `exp-set-cache SIZE`：改快取容量並清空 | nginx 機器 |
| `nginx/bwlimit.sh` | `exp-bwlimit 300mbit`：限制送出頻寬（實驗二） | nginx 機器 |
| `nginx/netmon.py` | 每秒記錄網卡流量到 `/var/log/exp-netmon.csv` | nginx 機器 |
| `loadgen/install.sh` | 把 EC2 裝成壓測機：ffmpeg、uv、Locust | 壓測機 |
| `locustfile.py` | 觀眾模擬，每段寫一行 CSV 到 `results/raw/` | 壓測機 |
| `run_exp1.sh` | 實驗一：S3、nginx 50 / 100 / 200 段，各 10 分鐘交錯跑 | 壓測機 |

`results/raw/` 不進 git（見 `.gitignore`），整理後的摘要 CSV 與圖再放進 `results/`。

## 每段的紀錄欄位

`locustfile.py` 每下載一段寫一行：

| 欄位 | 意思 |
|---|---|
| `ts` | 送出請求的 unix 時間 |
| `run` | 這一輪的名字，例如 `exp1_1211_1400_nginx100` |
| `user` | 觀眾編號；同一個種子下，同編號的觀眾每輪點播順序都一樣 |
| `video`、`seg` | 影片 1〜50（1 最熱門）、段號 0〜9 |
| `target` | 向誰要的（S3 或 nginx 的網址） |
| `status`、`bytes`、`error` | HTTP 狀態碼、收到的位元組數、錯誤訊息 |
| `dl_ms` | 送出請求到該段下載完成的毫秒數（提案的「下載時間」） |
| `cache` | nginx 回的 `X-Cache-Status`：`HIT` 命中、`MISS` 未命中；直接讀 S3 時為 `-` |

## 第一週：建環境並跑實驗一

以下用 Learner Lab 的 AWS Console 與 CloudShell 操作，機器一律用 **Ubuntu 24.04、c5.large**，
IAM instance profile 選 **LabInstanceProfile**（D1：Lab 不能自建 Role），金鑰選 **vockey**
（Learner Lab 頁面 AWS Details 可以下載 `labsuser.pem`；us-west-2 沒有 vockey 的話自己建一組，下面的
`labsuser.pem` 換成那組金鑰）。

### 1. 建實驗 bucket（CloudShell，us-east-1）

```bash
git clone https://github.com/cloudtube-g9/CloudTube && cd CloudTube/experiments
bash setup_bucket.sh
```

記下最後印出的 `BUCKET` 和 `S3_URL`。這時還沒開放任何 IP，第 3 步再加。

### 2. 開兩台機器（us-west-2）

1. 建一個 Security Group `exp-sg`：
   - 22：來源是自己的 IP（從筆電 SSH）
   - 22、443：來源是 `exp-sg` 自己（壓測機 SSH 到 nginx、向 nginx 要片段）
2. 開兩台 EC2，**放在同一個子網路**（同一個可用區），Security Group 都選 `exp-sg`，
   在「進階詳細資訊 → 使用者資料」貼上下面的內容（`BUCKET` 換成第 1 步的值）。
   分支在合併到 main 之前先用 `exp/cache-testbed`。

   **exp-nginx**：

   ```bash
   #!/bin/bash
   git clone -b exp/cache-testbed https://github.com/cloudtube-g9/CloudTube /opt/CloudTube
   bash /opt/CloudTube/experiments/nginx/install.sh cloudtube-exp-123456789012
   ```

   **exp-loadgen-1**（硬碟改成 20 GB，要放 50 部影片）：

   ```bash
   #!/bin/bash
   git clone -b exp/cache-testbed https://github.com/cloudtube-g9/CloudTube /home/ubuntu/CloudTube
   bash /home/ubuntu/CloudTube/experiments/loadgen/install.sh
   ```

3. 各配一個 Elastic IP。bucket 用 IP 判斷誰可以讀，機器重開 IP 不能變。

### 3. 讓兩台機器讀得到 bucket（CloudShell）

```bash
bash setup_bucket.sh NGINX的EIP LOADGEN的EIP
```

### 4. 產生並上傳測試影片（exp-loadgen-1）

```bash
cd ~/CloudTube
tmux new -s gen      # 斷線也不會中斷，之後用 tmux attach -t gen 回來看
uv run python experiments/gen_videos.py --out ~/exp-videos --upload cloudtube-exp-123456789012
```

最後一行會印出 `SEG_BYTES=...`（平均每段大小），記下來給第 6 步用。

### 5. 確認環境

在 exp-loadgen-1 上（`NGINX_IP` 用 nginx 的私有 IP）：

```bash
S3_URL=https://cloudtube-exp-123456789012.s3.us-east-1.amazonaws.com
curl -s -o /dev/null -w "%{http_code} %{size_download}\n" $S3_URL/videos/v01/seg_000.ts   # 200 2250000 左右
curl -sk -o /dev/null -D - https://NGINX_IP/videos/v01/seg_000.ts | grep X-Cache          # MISS
curl -sk -o /dev/null -D - https://NGINX_IP/videos/v01/seg_000.ts | grep X-Cache          # HIT
```

從筆電把 Lab 的金鑰傳到壓測機，讓它能 SSH 到 nginx 清快取：

```bash
scp -i labsuser.pem labsuser.pem ubuntu@LOADGEN的EIP:~/.ssh/id_rsa
ssh -i labsuser.pem ubuntu@LOADGEN的EIP chmod 600 .ssh/id_rsa
ssh -i labsuser.pem ubuntu@LOADGEN的EIP ssh -o StrictHostKeyChecking=accept-new ubuntu@NGINX_IP sudo exp-set-cache 219727k
```

### 6. 跑實驗一（exp-loadgen-1，約 45 分鐘）

```bash
cd ~/CloudTube
tmux new -s exp1
S3_URL=https://cloudtube-exp-123456789012.s3.us-east-1.amazonaws.com \
NGINX_URL=https://NGINX_IP NGINX_SSH=ubuntu@NGINX_IP \
SEG_BYTES=第4步印出的數字 bash experiments/run_exp1.sh
```

先用 `DURATION=1m ORDER="s3 nginx100"` 試跑一次，確認 `experiments/results/raw/` 有資料再跑正式的。

結果在 `experiments/results/raw/exp1_日期_時間_*`：每組一份逐段紀錄、Locust 的統計，
加上 `_runs.csv`（每輪起訖時間）、`_netmon.csv`（nginx 每秒流量）、`_nginx_access.log`。
從筆電抓回來：

```bash
scp -i labsuser.pem -r ubuntu@LOADGEN的EIP:~/CloudTube/experiments/results/raw ./exp1-raw
```

### 收工

不用時把兩台 EC2 **停止**，不要終止（影片在 loadgen 硬碟上，nginx 設定也在）。Elastic IP 留著，
重開後 IP 不變，bucket policy 不用改。

## 本機開發

```bash
uv run pytest experiments      # 選片、種子、快取容量換算的測試
```

Windows 上直接跑 `locust` 時，要先設定 `PYTHONUTF8=1`：Locust 會讀 `pyproject.toml`，裡面有中文，
不用 UTF-8 模式會讀取失敗。EC2（Linux）不需要。

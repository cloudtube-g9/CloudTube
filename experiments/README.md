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
| `setup_ec2.sh` | 在 us-west-2 開 nginx 與壓測機、配 Elastic IP、更新 bucket policy | CloudShell |
| `deploy.ps1` | 把程式傳到兩台 EC2 並安裝（repo 私有，EC2 不能 git clone） | 自己的 Windows 電腦 |
| `nginx/install.sh` | 把 EC2 裝成快取節點：nginx 設定、自簽憑證、管理指令、流量紀錄 | nginx 機器 |
| `nginx/exp.conf` | nginx 快取設定（LRU、回源重用連線、`X-Cache-Status` 標頭） | nginx 機器 |
| `nginx/set-cache.sh` | `exp-set-cache SIZE`：改快取容量並清空 | nginx 機器 |
| `nginx/bwlimit.sh` | `exp-bwlimit 300mbit`：限制送出頻寬（實驗二） | nginx 機器 |
| `nginx/netmon.py` | 每秒記錄網卡流量到 `/var/log/exp-netmon.csv` | nginx 機器 |
| `loadgen/install.sh` | 把 EC2 裝成壓測機：ffmpeg、uv、Locust | 壓測機 |
| `locustfile.py` | 觀眾模擬，每段寫一行 CSV 到 `results/raw/` | 壓測機 |
| `run_exp1.sh` | 實驗一：S3、nginx 50 / 100 / 200 段，各 10 分鐘交錯跑 | 壓測機 |
| `router.py` | 實驗二的路由 API：決定每次觀看去哪台快取或 S3 | exp-loadgen-1 |
| `run_exp2.sh` | 實驗二：1〜3 台快取 × 50〜400 人 × 三種分法，共 30 輪 | exp-loadgen-1 |
| `setup_exp2_ec2.sh` | 實驗二多開 2 台 nginx、2 台壓測機，更新 bucket policy | CloudShell |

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

機器一律是 **Ubuntu 24.04、c5.large**，掛 **LabInstanceProfile**（D1：Lab 不能自建 Role），
金鑰用 Learner Lab 的 **vockey**。repo 是私有的，EC2 和 CloudShell 都不能直接 `git clone`，
所以 AWS 上的指令都由自己的 Windows 電腦送過去。

事前準備：Learner Lab 頁面按 **Start Lab**，等左上角 AWS 變綠點；按 **AWS Details → Download PEM**
下載 `labsuser.pem`，放在 repo 資料夾的**上一層**（例如 repo 在 `D:\CloudTube\CloudTube`，金鑰放
`D:\CloudTube\labsuser.pem`），不要放進 repo。

> Learner Lab 頁面上的終端機權限不夠（不能建 bucket），一律用 AWS Console 裡的 **CloudShell**。

### 1. 建 bucket 與兩台機器（CloudShell）

1. 點 Learner Lab 左上角的 **AWS** 進入 Console，確認右上角區域是 **美國（北維吉尼亞）**，
   開 **CloudShell**（左下角或上方工具列的 `>_`）。
2. CloudShell 右上 **動作 → 上傳檔案**，上傳 `experiments/setup_bucket.sh` 和 `experiments/setup_ec2.sh`。
3. 執行（`MYIP` 是自己電腦的公開 IP，PowerShell 裡 `curl.exe -s https://checkip.amazonaws.com` 可以查）：

   ```bash
   bash setup_bucket.sh
   MYIP=140.115.1.2 bash setup_ec2.sh
   ```

   `setup_ec2.sh` 會把 vockey 匯入 us-west-2、建 `exp-sg`、在同一個可用區開 `exp-nginx` 和
   `exp-loadgen-1`（20 GB 硬碟）、配 Elastic IP，並把兩個 IP 寫進 bucket policy。
   最後的表格記下兩台的**公開 IP** 和 nginx 的**私有 IP**。

### 2. 安裝兩台機器（自己的電腦）

在 repo 根目錄的 PowerShell：

```powershell
.\experiments\deploy.ps1 -Nginx NGINX公開IP -Loadgen LOADGEN公開IP -Bucket cloudtube-exp-帳號ID
```

會把 commit 過的程式傳上去，裝好 nginx 快取與壓測機（ffmpeg、uv、Locust），並讓壓測機能 SSH 到 nginx
（`run_exp1.sh` 每輪開始前要清快取）。之後程式有改，commit 後加 `-CopyOnly` 再跑一次就好。

下面的指令都在壓測機上執行：

```powershell
ssh -i $env:USERPROFILE\.ssh\cloudtube-lab.pem ubuntu@LOADGEN公開IP
```

### 3. 產生並上傳測試影片（壓測機，約 30 分鐘）

```bash
cd ~/CloudTube
nohup ~/.local/bin/uv run python experiments/gen_videos.py --out ~/exp-videos --jobs 2 \
  --upload cloudtube-exp-帳號ID > ~/gen.log 2>&1 &
```

斷線也不會中斷。`ls ~/exp-videos | wc -l` 看做到第幾部，`cat ~/gen.log` 看結果。
最後一行的 `SEG_BYTES=...`（平均每段大小）給第 5 步用。c5.large 上每部約 34 秒，每段平均約 2.32 MB
（比 3 Mbps × 6 秒多 3%，是 TS 封裝的額外開銷）。

### 4. 確認環境（壓測機）

```bash
S3_URL=https://cloudtube-exp-帳號ID.s3.us-east-1.amazonaws.com
NGINX=172.31.x.x   # nginx 的私有 IP
curl -s -o /dev/null -w "%{http_code} %{size_download}\n" $S3_URL/videos/v01/seg_000.ts   # 200 和片段大小
curl -sk -o /dev/null -D - https://$NGINX/videos/v01/seg_000.ts | grep X-Cache            # MISS
curl -sk -o /dev/null -D - https://$NGINX/videos/v01/seg_000.ts | grep X-Cache            # HIT
```

### 5. 跑實驗一（壓測機，約 45 分鐘）

先試跑 1 分鐘，確認 `experiments/results/raw/` 有資料：

```bash
cd ~/CloudTube
export S3_URL NGINX_URL=https://$NGINX NGINX_SSH=ubuntu@$NGINX SEG_BYTES=第3步的數字
DURATION=1m ORDER="s3 nginx100" TAG=trial bash experiments/run_exp1.sh
```

沒問題就跑正式的（背景執行，斷線不影響）：

```bash
nohup bash experiments/run_exp1.sh > ~/exp1.log 2>&1 &
```

結果在 `experiments/results/raw/exp1_日期_時間_*`：每組一份逐段紀錄、Locust 的統計，
加上 `_runs.csv`（每輪起訖時間）、`_netmon.csv`（nginx 每秒流量）、`_nginx_access.log`。
抓回自己的電腦：

```powershell
scp -i $env:USERPROFILE\.ssh\cloudtube-lab.pem -r ubuntu@LOADGEN公開IP:CloudTube/experiments/results/raw experiments/results/
```

### 收工

不用時把兩台 EC2 **停止**，不要終止（影片在壓測機硬碟上，nginx 設定也在）。Elastic IP 留著，
重開後 IP 不變，bucket policy 不用改。Learner Lab 按 End Lab 時機器會被停止，下次 Start Lab 後
確認 EC2 Console（us-west-2）裡兩台是「執行中」，沒有的話手動啟動。

## 實驗二：快取台數與觀眾人數

觀眾按下播放時先問 `router.py`（路由 API）這次觀看去哪裡，分法有三種：

| 分法 | 怎麼分 |
|---|---|
| `none` | 全部讀 S3（基準） |
| `random` | 平均分：隨機分到任一台快取 |
| `video` | 依影片分：第 v 部影片固定去第 (v−1) mod N 台，熱門影片平均分散到各台 |

分到的那台「過去 60 秒內分到的觀看數」達到上限時（每台 300 Mbps ÷ 每人約 3.1 Mbps ≈ 96 人），
這次觀看改讀 S3。每台 nginx 用 `exp-bwlimit` 真的把送出頻寬限制在 300 Mbps。

`run_exp2.sh` 共 30 輪（5 種人數 × none、1 台、2 台 × 2 種、3 台 × 2 種），每輪 10 分鐘、約 5.5 小時，
分 `PART=1`、`PART=2` 兩次跑。Locust 以 master / worker 分散在 3 台壓測機，master 和路由 API
在 exp-loadgen-1 上。

### 建環境

1. CloudShell 上傳 `experiments/setup_exp2_ec2.sh`（和 `setup_bucket.sh` 放同一個資料夾），執行：

   ```bash
   bash setup_exp2_ec2.sh
   ```

   會多開 `exp-nginx-2`、`exp-nginx-3`、`exp-loadgen-2`、`exp-loadgen-3`，讓 `exp-sg` 內所有 TCP 互通
   （Locust 5557、路由 API 8080），並把所有實驗機器的公開 IP 寫進 bucket policy。
   Learner Lab 每區最多 5 個 Elastic IP，新的 4 台沒有固定 IP：**每次開機後**都要跑
   `REFRESH_ONLY=1 bash setup_exp2_ec2.sh` 更新 bucket policy，否則它們讀不到 S3。
2. 自己的電腦安裝新機器（逗號分隔，壓測機第一台放 exp-loadgen-1）：

   ```powershell
   .\experiments\deploy.ps1 -Nginx IP1,IP2,IP3 -Loadgen IP1,IP2,IP3 -Bucket cloudtube-exp-帳號ID
   ```

### 執行（exp-loadgen-1）

```bash
cd ~/CloudTube
export S3_URL=https://cloudtube-exp-帳號ID.s3.us-east-1.amazonaws.com SEG_BYTES=第3步的數字
export NGINX_IPS="nginx私有IP1 nginx私有IP2 nginx私有IP3" LOADGEN_IPS="loadgen私有IP1 loadgen私有IP2 loadgen私有IP3"
DURATION=1m USERS_LIST=100 TAG=trial2 bash experiments/run_exp2.sh   # 試跑：100 人的 6 輪各 1 分鐘
PART=1 TAG=exp2 nohup bash experiments/run_exp2.sh > ~/exp2_part1.log 2>&1 &
```

第二次（另一個 Lab 時段）把 `PART=1` 改成 `PART=2`，`TAG` 維持 `exp2`，結果檔名就接得起來。
每輪多一份 `_router_stats.json`（各台與 S3 分到幾次觀看）；逐段紀錄的 `target` 欄就是「分到哪裡」。

## 結果整理（自己的電腦）

原始紀錄放在 `experiments/results/raw/`（不進 git），然後：

```bash
uv run python experiments/export_exp1.py     # 實驗一轉成 C 約定的格式 → results/exp1/
uv run python experiments/plot_exp1.py       # 實驗一的圖表 q1〜q3 → results/exp1/
uv run python experiments/analyze_exp2.py    # 實驗二的彙整、成本、圖表 → results/exp2/
```

實驗二的結論寫在 [results/exp2/README.md](results/exp2/README.md)。圖表文字是英文，用 Segoe UI 字型，建議在 Windows 上產生。

## 本機開發

```bash
uv run pytest experiments      # 選片、種子、快取容量換算的測試
```

Windows 上直接跑 `locust` 時，要先設定 `PYTHONUTF8=1`：Locust 會讀 `pyproject.toml`，裡面有中文，
不用 UTF-8 模式會讀取失敗。EC2（Linux）不需要。

# CloudTube

部署在 AWS 上的自架影音平台，用一行指令就能建好整套環境。上傳的影片會切成多段，由多台 EC2 同時轉檔，再合併成可以切換畫質的 HLS 串流。

[Demo 影片](https://youtu.be/ibly_7qwC6w) · [架構與部署](infra/README.md) · [設計決定](docs/decisions.md)

## 為什麼做這個

學校、社團和小型媒體想自己掌控影音內容，通常會從一台伺服器開始，但很快會遇到幾個問題。CloudTube 的做法如下：

| 單一伺服器的問題 | CloudTube 的做法 |
|---|---|
| 不容易部署和重建 | CloudFormation 範本加上一個部署腳本 |
| 長影片轉檔很慢 | 切段後由多台 Worker 平行轉檔 |
| 撐不住尖峰流量 | Web 依 CPU、Worker 依排隊數自動擴展 |
| 一台故障就全站中斷 | Web 和 Worker 都跨兩個 Availability Zone |
| 網路慢時播放卡頓 | 360p、720p、1080p 多畫質自動切換 |

## 架構

![CloudTube 架構](infra/architecture.svg)

一部影片從上傳到播放：

1. 使用者以 Cognito 登入，瀏覽器用預簽章網址把影片直接上傳到 S3，不經過 Web 伺服器。
2. S3 通知 SQS，一台 Worker 用 FFmpeg 把影片切段，每段送出一則轉檔訊息。
3. 多台 Worker 平行轉檔，進度記錄在 DynamoDB。同一段重複處理也不會重複計數。
4. 最後一段完成時產生 HLS 播放清單，不需要重新編碼。
5. 觀眾經由 ALB 觀看，影片片段由 Web 上的 nginx 快取，沒有命中才讀取 S3。

聲音整部只編碼一次、影像保留原始時間戳，所以播放到分段交界時不會停頓。細節見 [Worker 設計文件](worker/docs/design.md)。

## 實測結果

2026 年 12 月在 AWS Academy Learner Lab 測試，完整紀錄在 [infra/SPEC.md](infra/SPEC.md)。

| 項目 | 結果 |
|---|---|
| 從空帳號部署整套環境 | 約 10 分鐘，已有 AMI 時約 7 分鐘 |
| 上傳 15.4 分鐘的影片 | 切成 31 段，Worker 由 1 台擴到 6 台，約 9 分鐘後可以播放 |
| 終止一台 Web | 80 秒補回，27 次請求中 2 次失敗 |
| 部署無法啟動的版本 | 2 分鐘內自動回復舊版，網站沒有中斷 |

## 快取實驗

我們另外做了兩個實驗，比較直接讀 S3 和透過 nginx 快取的差別：

- **[實驗一](experiments/results/exp1/README.md)，快取容量**：50 位觀眾時，450 MB 快取的命中率為 63%，下載時間中位數由 132 ms 降到 5 ms，但最慢的 5% 請求反而變慢。
- **[實驗二](experiments/results/exp2/README.md)，快取台數與觀眾人數**：有多台快取時，同一部影片固定由同一台處理，命中率明顯高於隨機分配。快取的頻寬接近用滿時，直接讀 S3 比較快。

## 部署

需要 AWS CLI 和 Learner Lab 帳號。範本使用 Learner Lab 內建的 `LabInstanceProfile`，部署到一般 AWS 帳號前要先換成自己的 IAM Role。

```bash
infra/scripts/deploy.sh      # 建立或更新整套環境
infra/scripts/teardown.sh    # 刪除環境和所有上傳的影片
```

NAT Gateway、ALB 和 EC2 開著就會計費，不用時請關閉。憑證是自簽的，瀏覽器第一次開啟會出現警告。其他選項見 [infra/README.md](infra/README.md)。

## 專案結構

| 目錄 | 內容 | 負責 |
|---|---|---|
| [`infra/`](infra/) | CloudFormation 範本、AMI、部署腳本 | [@kencsie](https://github.com/kencsie) |
| [`web/`](web/) | Flask 網站、API、Cognito 登入 | [@patrick0330](https://github.com/patrick0330) |
| [`worker/`](worker/) | 切割、平行轉檔、播放清單、監控 | [@amy1260](https://github.com/amy1260) |
| [`experiments/`](experiments/) | 快取實驗的環境、壓測腳本與結果 | [@gelato0423](https://github.com/gelato0423) |
| [`docs/`](docs/) | [介面約定](docs/contracts.md)、[設計決定](docs/decisions.md) | 全組 |

## 開發

需要 [uv](https://docs.astral.sh/uv/) 和 FFmpeg，Python 3.12 由 uv 自動安裝。

```bash
uv sync --all-groups            # 安裝依賴與開發工具
uv run ruff check .             # 靜態檢查
uv run ruff format .            # 排版
uv run pytest                   # 測試
```

- 修改以 PR 合併到 `main`，GitHub Actions 會執行同樣的檢查。
- 改到 [docs/contracts.md](docs/contracts.md) 時，相關的組員都要看過。
- 憑證、`.env`、影片檔和實驗原始紀錄不進 git。
- 依賴依模組分組，新增時指定 group，例如 `uv add --group worker <套件>`，並一起 commit `uv.lock`。

## 已知限制

- 只部署在單一 AWS Region。
- 應用程式 log 留在各台 EC2，沒有集中存放。
- Learner Lab 不能自建 IAM Role 和使用 CloudFront，所以改用 LabRole 和 nginx 快取，原因見 [設計決定](docs/decisions.md)。

雲端平台實務與應用課程期末專題，第 9 組。

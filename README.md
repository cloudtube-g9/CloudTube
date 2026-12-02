# CloudTube

用 CloudFormation 一鍵部署在 AWS 上的影片上傳與串流平台。核心是分段平行轉檔：一部影片切成多段，由多台 EC2 Worker 同時轉成三種畫質的 HLS，再串成一份播放清單，合併時不重新編碼。

雲端平台實務與應用 期末專題，12/23 期末報告。

## 文件

- [docs/proposal.pdf](docs/proposal.pdf)：提案，整體設計以它為準
- [docs/contracts.md](docs/contracts.md)：組員之間的介面約定（S3、DynamoDB、SQS、HLS、環境變數、API）
- [docs/decisions.md](docs/decisions.md)：與提案不同的設計決定

## 目錄與負責人

| 目錄 | 內容 | 負責 |
|---|---|---|
| `infra/` | CloudFormation、AMI、部署腳本 | 組員 A |
| `web/` | Flask 網站、3 個頁面、API、Cognito 登入 | 組員 B |
| `worker/` | 切割、分段轉檔、完成計數、播放清單 | 組員 C |
| `experiments/` | 實驗一、二的環境、壓測腳本與分析 | 組員 D |

## 開發環境

需要 [uv](https://docs.astral.sh/uv/) 與 ffmpeg。Python 3.12 由 uv 依 `.python-version` 自動安裝。

```bash
uv sync --all-groups            # 安裝 web、worker、experiments 的依賴與開發工具
uv run ruff check .             # 靜態檢查
uv run ruff format .            # 排版
uv run pytest                   # 測試
```

依賴都寫在根目錄的 `pyproject.toml`，依模組分成 `web`、`worker`、`experiments` 三個 group，大家都用到的（boto3）放在 `dependencies`。新增時指定 group，例如 `uv add --group worker ffmpeg-python`，並把更新後的 `uv.lock` 一起 commit。

PR 送出後 GitHub Actions 會跑同樣的檢查（`.github/workflows/ci.yml`）。

## 協作規則

- 每人在自己的 Learner Lab 開發，整合與 demo 用同一個人的 Lab。程式與範本裡不寫死帳號 ID 或資源名稱。
- main 只接受 PR。分支命名 `infra/...`、`web/...`、`worker/...`、`exp/...`。
- 改到 `docs/contracts.md` 的 PR，相關組員都要看過。偏離提案的決定確定後，記到 `docs/decisions.md`。
- 憑證、`.env`、影片檔、實驗原始紀錄不進 git。
- 各模組內部的結構由負責的組員自己決定。

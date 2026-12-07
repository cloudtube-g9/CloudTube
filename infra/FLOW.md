# 基礎架構檔案的前後順序

箭頭表示前者完成後才能做後者。✅ 表示已經放進 `infra/` 可以看了，其餘檔案暫放在 repo 根目錄的隱藏資料夾 `.infra-pending/week1/`、`.infra-pending/week2/`，看完前一個再搬出來。

CloudFront 在 Learner Lab 不能用，第 2 週改做 nginx 快取（decisions.md D2）。

## 第 1 週（11/26–12/6）：網路、AMI、Web

```mermaid
flowchart TD
    N["① templates/network.yaml ✅<br/>VPC、子網路、NAT、Endpoint、SG、Bastion、ALB<br/>SPEC：NET、SEC、LB-01"]
    A["② scripts/build-ami.sh（與 lib.sh）<br/>做出 cloudtube-base AMI<br/>SPEC：AMI-01、AMI-02"]
    C["③ templates/compute.yaml 第 1 週版<br/>Web Launch Template、Target Group、HTTP Listener、Web ASG<br/>Web 機器只跑回應 /healthz 的 nginx<br/>SPEC：DEP-02、LB-02、LB-03、ASG-01、ASG-02"]

    N -->|"public 子網路"| A
    N -->|"子網路、SG、ALB"| C
    A -->|"AMI ID"| C
```

部署指令（在 repo 根目錄執行）：

```bash
# ① 網路，AdminCidr 是你目前的對外 IP
aws cloudformation deploy --region us-east-1 --stack-name cloudtube-network \
  --template-file infra/templates/network.yaml \
  --parameter-overrides AdminCidr=$(curl -s https://checkip.amazonaws.com)/32

# ② AMI，最後一行印出 AMI ID
infra/scripts/build-ami.sh

# ③ Web
aws cloudformation deploy --region us-east-1 --stack-name cloudtube-compute \
  --template-file infra/templates/compute.yaml --parameter-overrides AmiId=ami-xxxxxxxx

# 收工：先刪 compute 再刪 network，NAT 和 ALB 才不會整晚計費
aws cloudformation delete-stack --region us-east-1 --stack-name cloudtube-compute
aws cloudformation wait stack-delete-complete --region us-east-1 --stack-name cloudtube-compute
aws cloudformation delete-stack --region us-east-1 --stack-name cloudtube-network
```

## 第 2 週（12/7–12/13）：資料、nginx 快取、HTTPS、Worker、部署腳本

```mermaid
flowchart TD
    N["第 1 週 network.yaml"]
    D["④ templates/data.yaml<br/>S3、DynamoDB、SQS、Cognito<br/>SPEC：S3、DDB、SQS、COG"]
    B["⑤ boot.sh、systemd/、nginx/<br/>EC2 開機流程與 nginx 快取<br/>SPEC：DEP-03–05、NGX"]
    R["⑥ scripts/release.sh<br/>把程式碼打包上傳<br/>SPEC：DEP-01、OPS-02"]
    C["⑦ templates/compute.yaml 第 2 週版<br/>正式開機流程、HTTPS、Worker ASG、滾動更新<br/>SPEC：DEP-04、LB-04、ASG-03–05"]
    P["⑧ scripts/deploy.sh、teardown.sh、env-local.sh<br/>一次部署、一次刪除、本機 .env<br/>SPEC：OPS-01、OPS-03、OPS-04"]

    N -->|"S3 Endpoint ID、網站網址"| D
    B -->|"打包進去"| R
    D -->|"bucket、佇列、Cognito 的名稱"| C
    R -->|"release 檔名"| C
    B -->|"user data 呼叫"| C
    C --> P
```

⑥ 打包時需要 B 的 `web/app.py`，Worker 要等 C 的 `worker/__main__.py`，在那之前 Worker 台數設為 0。

# 基礎架構實作規格（草案 v0.5）

本文件定義 `infra/` 要實作的每一項需求。需求分兩層：`NET-04` 這類是需求群組，`NET-04.2` 這類是子項。每個子項只規定一件事，並有自己的驗收方式。commit 與 PR 標題引用子項編號，例如 `infra: NET-04.2 NAT Gateway A`。編號依類別而定，不代表實作順序。

資源名稱、路徑與環境變數以 [contracts.md](../docs/contracts.md) 為準，兩份文件不一致時先改 contracts.md。標示**待確認**的數值尚未和組員對齊。

依提案的時程，實作分兩個時期：

| 時期 | 期間 | 做法 | 需求 |
|---|---|---|---|
| 第 1 週 | 11/26–12/6 | 以 CloudFormation 建網路與 Web（`network.yaml`、第 1 週版 `compute.yaml`），以腳本建 AMI | GEN-01、GEN-02、NET、SEC、AMI-01、AMI-02、DEP-02、LB-01–LB-03、ASG-01、ASG-02 |
| 第 2 週 | 12/7–12/13 | 補上資料層、nginx 快取（取代 CloudFront，decisions.md D2）、HTTPS、Worker 與部署腳本 | 其餘全部 |

提案原本安排第 1 週用 Console 手動建置、第 2 週再寫成 CloudFormation。改為一開始就寫範本，理由見 decisions.md D3。各檔案的前後順序見 [FLOW.md](FLOW.md)。

第 3 週（12/14–12/20）用 OPS-01 把整套平台部署到整合環境，不新增需求。

第 1 週 B、C 開發時，S3、DynamoDB、SQS 在各自的 Learner Lab 帳號依 contracts.md 的名稱自行建立，不等 A。

# 第 1 週（11/26–12/6）網路、AMI 與 Web

## GEN 共通

### GEN-01 區域與命名

| 編號 | 需求 | 驗收 |
|---|---|---|
| GEN-01.1 | 所有資源建在 `us-east-1` | 其他區域查不到 cloudtube 資源 |
| GEN-01.2 | 資源名稱（或 Name 標籤）以 `cloudtube-` 開頭 | 本文件列出的每個資源都能用名稱找到 |
| GEN-01.3 | 可加標籤的資源都加 `Project=cloudtube` | Resource Groups 以此標籤查詢，結果與本文件列出的資源一致 |

### GEN-02 IAM

| 編號 | 需求 | 驗收 |
|---|---|---|
| GEN-02.1 | 不建立任何 IAM Role、Policy 或 Instance Profile（decisions.md D1） | `grep 'AWS::IAM::' infra/templates/*.yaml` 沒有結果 |
| GEN-02.2 | 所有 EC2 掛 `LabInstanceProfile` | `describe-instances` 中每台 cloudtube 機器的 `IamInstanceProfile.Arn` 以 `/LabInstanceProfile` 結尾 |

## NET 網路

### NET-01 VPC

| 編號 | 需求 | 驗收 |
|---|---|---|
| NET-01.1 | 建立 `cloudtube-vpc`，CIDR `10.0.0.0/16` | `describe-vpcs` 的 `CidrBlock` 為 `10.0.0.0/16` |
| NET-01.2 | 開啟 DNS resolution | `describe-vpc-attribute --attribute enableDnsSupport` 為 true |

### NET-02 子網路

| 編號 | 名稱 | Logical ID | AZ | CIDR | 自動指派公有 IP |
|---|---|---|---|---|---|
| NET-02.1 | `cloudtube-public-a` | `PublicSubnetA` | us-east-1a | 10.0.0.0/24 | 開 |
| NET-02.2 | `cloudtube-public-b` | `PublicSubnetB` | us-east-1b | 10.0.1.0/24 | 開 |
| NET-02.3 | `cloudtube-private-a` | `PrivateSubnetA` | us-east-1a | 10.0.10.0/24 | 關 |
| NET-02.4 | `cloudtube-private-b` | `PrivateSubnetB` | us-east-1b | 10.0.11.0/24 | 關 |

驗收：`describe-subnets` 中每個子網路的 AZ、CIDR 與 `MapPublicIpOnLaunch` 與上表相符。

### NET-03 Internet Gateway 與 public 路由

| 編號 | 需求 | 驗收 |
|---|---|---|
| NET-03.1 | 建立 `cloudtube-igw` 並接上 `cloudtube-vpc` | `describe-internet-gateways` 的 Attachments 狀態為 available |
| NET-03.2 | 建立路由表 `cloudtube-public-rt`，`0.0.0.0/0` 指向 `cloudtube-igw` | `describe-route-tables` 有這條路由，狀態 active |
| NET-03.3 | `cloudtube-public-rt` 關聯 NET-02.1 與 NET-02.2 | 兩個 public 子網路的關聯路由表都是 `cloudtube-public-rt` |
| NET-03.4 | public 子網路可以連到網際網路 | Bastion（NET-06）上 `curl -sI https://aws.amazon.com` 回 200 |

### NET-04 NAT Gateway 與 private 路由

| 編號 | 需求 | 驗收 |
|---|---|---|
| NET-04.1 | 配置兩個 EIP，`cloudtube-nat-a-eip` 與 `cloudtube-nat-b-eip` | `describe-addresses` 顯示兩個 EIP 各關聯到一個 NAT Gateway |
| NET-04.2 | 建立 `cloudtube-nat-a`，放在 `cloudtube-public-a`，連線類型 public | 狀態 available，`SubnetId` 為 public-a |
| NET-04.3 | 建立 `cloudtube-nat-b`，放在 `cloudtube-public-b`，連線類型 public | 狀態 available，`SubnetId` 為 public-b |
| NET-04.4 | 建立 `cloudtube-private-rt-a`，`0.0.0.0/0` 指向 `cloudtube-nat-a`，關聯 `cloudtube-private-a` | 路由與關聯都存在 |
| NET-04.5 | 建立 `cloudtube-private-rt-b`，`0.0.0.0/0` 指向 `cloudtube-nat-b`，關聯 `cloudtube-private-b` | 路由與關聯都存在 |
| NET-04.6 | 兩個 AZ 的出網路徑互不依賴 | `cloudtube-private-rt-a` 的路由沒有引用 `cloudtube-nat-b`，反之亦然 |
| NET-04.7 | private 子網路可以連到網際網路 | 兩個 AZ 各一台 Web EC2 上 `curl -sI https://pypi.org` 都回 200 |

### NET-05 Gateway Endpoints

| 編號 | 需求 | 驗收 |
|---|---|---|
| NET-05.1 | 建立 S3 Gateway Endpoint `cloudtube-s3-endpoint`，服務 `com.amazonaws.us-east-1.s3` | `describe-vpc-endpoints` 狀態 available，類型 Gateway |
| NET-05.2 | S3 Endpoint 關聯兩張 private 路由表 | `RouteTableIds` 包含 private-rt-a 與 private-rt-b，不含 public-rt |
| NET-05.3 | 建立 DynamoDB Gateway Endpoint `cloudtube-ddb-endpoint`，服務 `com.amazonaws.us-east-1.dynamodb` | 狀態 available，類型 Gateway |
| NET-05.4 | DynamoDB Endpoint 關聯兩張 private 路由表 | 同 NET-05.2 |
| NET-05.5 | private 路由表出現 endpoint 路由 | 兩張 private 路由表各有兩條目的地為 `pl-` prefix list 的路由 |

### NET-06 Bastion

| 編號 | 需求 | 驗收 |
|---|---|---|
| NET-06.1 | 建立 `cloudtube-bastion`：AL2023、t3.micro、`cloudtube-public-a`、key pair `vockey`、SG `cloudtube-bastion-sg` | `describe-instances` 各欄位相符，狀態 running |
| NET-06.2 | Bastion 有公有 IP | `PublicIpAddress` 不為空 |
| NET-06.3 | 可以經 Bastion 跳到 private 機器 | `ssh -i labsuser.pem -J ec2-user@{bastion} ec2-user@{web 私有 IP}` 登入成功 |
| NET-06.4 | 平時停止，需要除錯時才啟動，不放進 ASG（提案 4.1 節） | 沒有在除錯時，Bastion 狀態為 stopped |
| NET-06.5 | AMI 以 `AWS::SSM::Parameter::Value<AWS::EC2::Image::Id>` 參數取得，不寫死 ID | `network.yaml` 中沒有 `ami-` 開頭的字串 |

## SEC Security Groups

每個 SG 都建在 `cloudtube-vpc`。表上沒列的入站規則一律不開。

### SEC-01 `cloudtube-alb-sg`

| 編號 | 需求 | 驗收 |
|---|---|---|
| SEC-01.1 | 入站 TCP 80，來源 `0.0.0.0/0` | `describe-security-groups` 的 `IpPermissions` 有此規則 |
| SEC-01.2 | 入站 TCP 443，來源 `0.0.0.0/0`。提案 4.1 節只開 443，這裡多開 80：第 1 週還沒有憑證要用 80 驗收，第 2 週起 80 只做 301 轉到 HTTPS（LB-04.3） | 同上 |
| SEC-01.3 | 沒有其他入站規則 | `IpPermissions` 恰好兩條 |

### SEC-02 `cloudtube-bastion-sg`

| 編號 | 需求 | 驗收 |
|---|---|---|
| SEC-02.1 | 入站 TCP 22，來源為 stack 參數 `AdminCidr`，參數以 `AllowedPattern` 限制只接受 `/32` | 傳入 `0.0.0.0/0` 時部署失敗 |
| SEC-02.2 | 不允許 `0.0.0.0/0` 連 22 埠 | `IpPermissions` 中沒有 `0.0.0.0/0` |

### SEC-03 `cloudtube-web-sg`

| 編號 | 需求 | 驗收 |
|---|---|---|
| SEC-03.1 | 入站 TCP 80，來源 `cloudtube-alb-sg` | 規則的來源是 SG ID，不是 CIDR |
| SEC-03.2 | 入站 TCP 22，來源 `cloudtube-bastion-sg` | 同上 |
| SEC-03.3 | 沒有其他入站規則 | `IpPermissions` 恰好兩條 |

### SEC-04 `cloudtube-worker-sg`

| 編號 | 需求 | 驗收 |
|---|---|---|
| SEC-04.1 | 入站 TCP 22，來源 `cloudtube-bastion-sg` | 規則的來源是 SG ID |
| SEC-04.2 | 沒有其他入站規則 | `IpPermissions` 恰好一條 |

### SEC-05 出站規則

| 編號 | 需求 | 驗收 |
|---|---|---|
| SEC-05.1 | 四個 SG 的出站規則維持預設，全部協定送往 `0.0.0.0/0` | 每個 SG 的 `IpPermissionsEgress` 只有這一條 |

## AMI

### AMI-01 基底映像

| 編號 | 需求 | 驗收 |
|---|---|---|
| AMI-01.1 | 以當下最新的 AL2023 x86_64 為基礎 | 建置機器的 `ImageId` 等於 SSM 參數 `/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64` 當時的值 |
| AMI-01.2 | ffmpeg 靜態版 6.x 以上，放在 `/usr/local/bin/ffmpeg` | `ffmpeg -version` 第一行版本號 ≥ 6 |
| AMI-01.3 | ffprobe 與 ffmpeg 同一版本，放在 `/usr/local/bin/ffprobe` | `ffprobe -version` 成功，版本與 ffmpeg 相同 |
| AMI-01.4 | 以 dnf 安裝 nginx，不設為開機啟動 | `nginx -v` 成功，`systemctl is-enabled nginx` 回 disabled |
| AMI-01.5 | uv 放在 `/usr/local/bin/uv` | `uv --version` 成功 |
| AMI-01.6 | 以 uv 安裝 Python 3.12 到 `/opt/uv/python`（`UV_PYTHON_INSTALL_DIR`），裝在 root 家目錄的話 `cloudtube` 使用者讀不到 | `UV_PYTHON_INSTALL_DIR=/opt/uv/python uv python find 3.12` 印出 `/opt/uv/python` 下的路徑 |
| AMI-01.7 | 以 dnf 安裝 `aws-cfn-bootstrap`，供 ASG-05.4 送 `cfn-signal` | `/opt/aws/bin/cfn-signal --help` 成功（它沒有 `--version` 選項） |
| AMI-01.8 | AMI 名稱 `cloudtube-base-{YYYYMMDD-HHMM}`（UTC），同一天重建不會撞名 | `describe-images --owners self` 查得到，狀態 available |
| AMI-01.9 | 建置用的暫時機器在 AMI 完成後終止 | EC2 中沒有 `cloudtube-ami-builder` 處於 running 或 stopped |

### AMI-02 建置腳本 `infra/scripts/build-ami.sh`

| 編號 | 需求 | 驗收 |
|---|---|---|
| AMI-02.1 | 基底映像從 SSM 參數取得，不寫死 ID | 腳本中沒有 `ami-` 開頭的字串 |
| AMI-02.2 | 在 `cloudtube-public-a` 開一台 t3.small 的 `cloudtube-ami-builder`，子網路 ID 從 `cloudtube-network` 的匯出值讀取 | 執行中可在 EC2 看到這台機器 |
| AMI-02.3 | 安裝步驟寫在 `infra/scripts/ami-install.sh`，以 user data 交給建置機，安裝 AMI-01.2–AMI-01.7 的軟體，任一項版本檢查失敗就中止 | 故意改錯下載網址時，腳本以非零結束碼退出 |
| AMI-02.4 | 建立 AMI-01.8 命名的 AMI，等到 available | `describe-images` 狀態 available |
| AMI-02.5 | 不論成功或失敗都終止 `cloudtube-ami-builder` | 成功與失敗兩種情況跑完後，EC2 中都沒有這台機器 |
| AMI-02.6 | 標準輸出的最後一行是 AMI ID | `build-ami.sh \| tail -1` 得到 `ami-` 開頭的字串 |

## DEP 部署

### DEP-02 Launch Templates

| 編號 | 需求 | 驗收 |
|---|---|---|
| DEP-02.1 | 建立 `cloudtube-web-lt`：AMI-01 的映像、t3.small、SG `cloudtube-web-sg` | `describe-launch-template-versions` 各欄位相符 |
| DEP-02.2 | 建立 `cloudtube-worker-lt`：AMI-01 的映像、c5.large、SG `cloudtube-worker-sg` | 同上 |
| DEP-02.3 | 兩者的 IAM instance profile 為 `LabInstanceProfile` | `IamInstanceProfile.Name` 相符 |
| DEP-02.4 | 兩者的 key pair 為 `vockey` | `KeyName` 相符 |
| DEP-02.5 | 兩者都要求 IMDSv2 | `MetadataOptions.HttpTokens` 為 required |
| DEP-02.6 | 兩者的根磁碟為 gp3、20 GB | `BlockDeviceMappings` 相符 |
| DEP-02.7 | Launch Template 不指定子網路，由 ASG 決定 | `NetworkInterfaces` 中沒有 `SubnetId` |
| DEP-02.8 | `cloudtube-web-lt` 第 1 週暫用的 user data：以只有一個 server 的設定取代 AL2023 預設的 `nginx.conf`，`/healthz` 回 200，再啟動 nginx。第 2 週由 DEP-04 取代 | 從 Launch Template 開一台，`curl localhost/healthz` 回 200 |
| DEP-02.9 | `cloudtube-worker-lt` 第 2 週隨 ASG-03 一起加入，第 1 週版 `compute.yaml` 沒有 Worker | 第 1 週部署後 `describe-launch-templates` 沒有 `cloudtube-worker-lt` |

## LB 負載平衡

### LB-01 ALB

| 編號 | 需求 | 驗收 |
|---|---|---|
| LB-01.1 | 建立 `cloudtube-alb`，類型 Application，Scheme internet-facing | `describe-load-balancers` 的 `Type` 與 `Scheme` 相符 |
| LB-01.2 | 放在 `cloudtube-public-a` 與 `cloudtube-public-b` | `AvailabilityZones` 列出兩個 AZ 與對應子網路 |
| LB-01.3 | SG 只有 `cloudtube-alb-sg` | `SecurityGroups` 只有一個 ID |
| LB-01.4 | ALB 正常運作 | `State.Code` 為 active |

### LB-02 Target Group

| 編號 | 需求 | 驗收 |
|---|---|---|
| LB-02.1 | 建立 `cloudtube-web-tg`：HTTP 80、target type instance、VPC `cloudtube-vpc` | `describe-target-groups` 各欄位相符 |
| LB-02.2 | 健康檢查 `GET /healthz`，成功碼 200 | `HealthCheckPath` 與 `Matcher.HttpCode` 相符 |
| LB-02.3 | 間隔 15 秒，逾時 5 秒，連續 2 次成功為健康，3 次失敗為不健康 | `HealthCheckIntervalSeconds`、`HealthCheckTimeoutSeconds`、`HealthyThresholdCount`、`UnhealthyThresholdCount` 相符 |
| LB-02.4 | Deregistration delay 30 秒 | `describe-target-group-attributes` 的 `deregistration_delay.timeout_seconds` 為 30 |
| LB-02.5 | ASG-01 的機器全部健康 | `describe-target-health` 中每台都是 healthy |

### LB-03 HTTP Listener

| 編號 | 需求 | 驗收 |
|---|---|---|
| LB-03.1 | ALB 的 80 埠 listener 轉發到 `cloudtube-web-tg` | `describe-listeners` 的 `DefaultActions` 為 forward |
| LB-03.2 | 從外部經 ALB 可以連到 Web | `curl http://{ALB DNS}/healthz` 回 200 |

## ASG 自動擴展

### ASG-01 Web ASG

| 編號 | 需求 | 驗收 |
|---|---|---|
| ASG-01.1 | 建立 `cloudtube-web-asg`，使用 `cloudtube-web-lt` 的最新版本 | `describe-auto-scaling-groups` 的 Launch Template 相符 |
| ASG-01.2 | 子網路為 `cloudtube-private-a` 與 `cloudtube-private-b` | `VPCZoneIdentifier` 相符 |
| ASG-01.3 | Min 2、Max 3。範本不寫 `DesiredCapacity`：有擴展政策時，寫了會在每次更新 stack 時把台數重設回去，不寫則從 Min 開始 | Min、Max 相符，部署後 Desired 為 2 |
| ASG-01.4 | 註冊到 `cloudtube-web-tg` | `TargetGroupARNs` 相符 |
| ASG-01.5 | 健康檢查類型 ELB，grace period 300 秒 | `HealthCheckType` 與 `HealthCheckGracePeriod` 相符 |
| ASG-01.6 | 兩台機器分散在兩個 AZ | 兩台的 `AvailabilityZone` 不同 |
| ASG-01.7 | 機器故障時自動補回，另一台持續服務 | 手動終止一台，5 分鐘內補回。期間每秒請求 `https://{ALB DNS}/healthz`，只有 ALB 偵測到故障前的少數請求可以失敗。突然故障無法避免這段空窗，有計畫的替換（ASG-05.5、縮減）會先移出 ALB，不會掉請求。2026-12-13 實測：80 秒補回，27 次請求中 2 次失敗 |

### ASG-02 Web 擴展政策

| 編號 | 需求 | 驗收 |
|---|---|---|
| ASG-02.1 | Target tracking，指標 `ASGAverageCPUUtilization`，目標 50 | `describe-policies` 相符 |
| ASG-02.2 | CPU 升高時擴展 | 兩台都執行 `stress-ng --cpu 2` 10 分鐘，ASG 擴到 3 台 |
| ASG-02.3 | CPU 回落時縮回 | 停止壓測後 15 分鐘內縮回 2 台 |

# 第 2 週（12/7–12/13）資料層、nginx 快取、HTTPS 與 Worker

## GEN 共通

### GEN-03 Stack 劃分

| Stack | 範本 | 內容 |
|---|---|---|
| `cloudtube-network` | `infra/templates/network.yaml` | NET、SEC、LB-01 |
| `cloudtube-data` | `infra/templates/data.yaml` | S3-02–S3-04、DDB、SQS、COG |
| `cloudtube-compute` | `infra/templates/compute.yaml` | DEP、LB-02–LB-04、ASG |
| `cloudtube-monitoring` | `worker/deploy/monitoring.yaml`（組員 C 維護） | 儀表板 `cloudtube-transcode`、DLQ 與錯誤率警報。只用名稱指向佇列和 ASG，不建其他 stack 的資源 |

| 編號 | 需求 | 驗收 |
|---|---|---|
| GEN-03.1 | 三個範本依上表劃分 | 每個資源只出現在一個範本中 |
| GEN-03.2 | 不使用 nested stack。ALB 的 DNS 名稱要先存在，才能產生 LB-04.4 的憑證與 COG-02.4 的 callback 網址 | 範本中沒有 `AWS::CloudFormation::Stack` |
| GEN-03.3 | 跨 stack 傳值用 `Export` 與 `Fn::ImportValue`，匯出名稱以 `cloudtube-` 開頭 | `aws cloudformation list-exports` 的名稱都符合 |
| GEN-03.4 | 範本通過靜態檢查 | `cfn-lint infra/templates/*.yaml` 沒有錯誤 |
| GEN-03.5 | 依 network、data、compute 的順序部署成功 | 三個 stack 狀態都是 `CREATE_COMPLETE` 或 `UPDATE_COMPLETE` |

## S3

### S3-01 Artifacts bucket

| 編號 | 需求 | 驗收 |
|---|---|---|
| S3-01.1 | 名稱 `cloudtube-artifacts-{account_id}`，由 OPS-01 在 stack 之外建立 | 三個 stack 的資源中都沒有這個 bucket |
| S3-01.2 | 封鎖公開存取的四項設定全部開啟 | `get-public-access-block` 四項皆為 true |
| S3-01.4 | `releases/` 存放程式碼封裝 | `aws s3 ls .../releases/` 列出 DEP-01 產生的檔案 |

### S3-02 Raw bucket

| 編號 | 需求 | 驗收 |
|---|---|---|
| S3-02.1 | 名稱 `cloudtube-raw-{account_id}` | bucket 存在 |
| S3-02.2 | 封鎖公開存取的四項設定全部開啟 | `get-public-access-block` 四項皆為 true |
| S3-02.3 | 生命週期：所有物件建立 7 天後刪除 | `get-bucket-lifecycle-configuration` 有 `Expiration.Days: 7` |
| S3-02.4 | 生命週期：未完成的 multipart upload 1 天後清除 | 有 `AbortIncompleteMultipartUpload.DaysAfterInitiation: 1` |
| S3-02.5 | CORS：`AllowedOrigins ["*"]`、`AllowedMethods ["PUT"]`、`AllowedHeaders ["*"]`、`MaxAgeSeconds 3000` | `get-bucket-cors` 相符 |
| S3-02.6 | 瀏覽器可以用預簽章網址上傳 | 在網頁中以預簽章網址 PUT 檔案成功，主控台沒有 CORS 錯誤 |

### S3-03 HLS bucket

| 編號 | 需求 | 驗收 |
|---|---|---|
| S3-03.1 | 名稱 `cloudtube-hls-{account_id}` | bucket 存在 |
| S3-03.2 | 封鎖公開存取的四項設定全部開啟。bucket policy 以 `aws:SourceVpce` 限定來源，S3 不視為公開，可以和這四項並存 | `get-public-access-block` 四項皆為 true，且 S3-03.4 的 policy 套用成功 |
| S3-03.3 | 生命週期：物件第 0 天轉為 `INTELLIGENT_TIERING` | `get-bucket-lifecycle-configuration` 相符 |
| S3-03.4 | Bucket policy：`Principal "*"` 可以 `s3:GetObject`，條件為 `aws:SourceVpce` 等於 NET-05.1 的 endpoint ID | `get-bucket-policy` 相符 |
| S3-03.5 | VPC 內不帶簽章可以讀取 | Web EC2 上 `curl -sI https://cloudtube-hls-{account_id}.s3.us-east-1.amazonaws.com/{key}` 回 200 |
| S3-03.6 | VPC 外無法讀取 | 從本機執行相同指令回 403 |

### S3-04 上傳事件通知

| 編號 | 需求 | 驗收 |
|---|---|---|
| S3-04.1 | Raw bucket 的 `s3:ObjectCreated:*` 事件，前綴篩選 `uploads/`，送到 `cloudtube-split` | `get-bucket-notification-configuration` 相符 |
| S3-04.2 | 上傳到 `uploads/` 會產生訊息 | 上傳 `uploads/test/source` 後，`cloudtube-split` 在 10 秒內收到一則訊息 |
| S3-04.3 | 上傳到其他前綴不會產生訊息 | 上傳 `chunks/test/0000.mp4` 後，30 秒內 `cloudtube-split` 沒有新訊息 |

## DDB

### DDB-01 `cloudtube-videos`

| 編號 | 需求 | 驗收 |
|---|---|---|
| DDB-01.1 | 名稱 `cloudtube-videos`，partition key `video_id`（S），沒有 sort key | `describe-table` 的 `KeySchema` 只有一個 HASH key |
| DDB-01.2 | 沒有 GSI 與 LSI | `GlobalSecondaryIndexes` 與 `LocalSecondaryIndexes` 不存在 |
| DDB-01.3 | 計費模式 on-demand | `BillingModeSummary.BillingMode` 為 `PAY_PER_REQUEST` |

## SQS

### SQS-01 佇列

| 編號 | 需求 | 驗收 |
|---|---|---|
| SQS-01.1 | `cloudtube-split-dlq`，保留 14 天 | `MessageRetentionPeriod` 為 1209600 |
| SQS-01.2 | `cloudtube-transcode-dlq`，保留 14 天 | 同上 |
| SQS-01.3 | `cloudtube-split`：可見逾時 600 秒、保留 4 天、接收 3 次後移到 `cloudtube-split-dlq` | `VisibilityTimeout` 600，`MessageRetentionPeriod` 345600，`RedrivePolicy.maxReceiveCount` 3 |
| SQS-01.4 | `cloudtube-transcode`：設定同上，DLQ 為 `cloudtube-transcode-dlq` | 同上 |
| SQS-01.5 | 重試失敗的訊息會進 DLQ | 送一則訊息到 `cloudtube-transcode`，接收 3 次都不刪除，第 4 次接收前訊息已出現在 DLQ |

### SQS-02 Queue policy

| 編號 | 需求 | 驗收 |
|---|---|---|
| SQS-02.1 | `cloudtube-split` 允許 `s3.amazonaws.com` 執行 `sqs:SendMessage`，條件為 `aws:SourceArn` 等於 raw bucket ARN，且 `aws:SourceAccount` 等於本帳號 | `get-queue-attributes --attribute-names Policy` 相符 |
| SQS-02.2 | policy 中沒有其他主體 | `Statement` 只有一條 |

## COG 登入

### COG-01 User Pool

| 編號 | 需求 | 驗收 |
|---|---|---|
| COG-01.1 | 名稱 `cloudtube-users` | `list-user-pools` 查得到 |
| COG-01.2 | 以 email 當帳號登入 | `UsernameAttributes` 為 `["email"]` |
| COG-01.3 | 自動驗證 email | `AutoVerifiedAttributes` 為 `["email"]` |
| COG-01.4 | 密碼規則由 B 提出，未提出前用 Cognito 預設值 | `Policies.PasswordPolicy` 與 B 的要求或預設值相符 |

### COG-02 App Client

| 編號 | 需求 | 驗收 |
|---|---|---|
| COG-02.1 | 名稱 `cloudtube-web`，不產生 client secret | `describe-user-pool-client` 沒有 `ClientSecret` |
| COG-02.2 | OAuth flow 為 authorization code | `AllowedOAuthFlows` 為 `["code"]` |
| COG-02.3 | Scope 為 `openid` 與 `email` | `AllowedOAuthScopes` 相符 |
| COG-02.4 | Callback URL 為 `{AppBaseUrl}/auth/callback` | `CallbackURLs` 相符 |
| COG-02.5 | 登出 URL 為 `{AppBaseUrl}/` | `LogoutURLs` 相符 |
| COG-02.6 | 身分來源只有 Cognito 本身 | `SupportedIdentityProviders` 為 `["COGNITO"]` |

### COG-03 Hosted UI 網域

| 編號 | 需求 | 驗收 |
|---|---|---|
| COG-03.1 | 網域前綴 `cloudtube-{account_id}` | `describe-user-pool-domain` 狀態 ACTIVE |
| COG-03.2 | 登入頁可以開啟 | 瀏覽器開 `https://cloudtube-{account_id}.auth.us-east-1.amazoncognito.com/login?client_id=...&response_type=code&redirect_uri=...` 顯示登入頁 |
| COG-03.3 | 登入後導回網站 | 註冊並登入後，網址變成 `{AppBaseUrl}/auth/callback?code=...` |

## DEP 部署

### DEP-01 Release 封裝（`infra/scripts/deploy.sh` 的打包步驟）

| 編號 | 需求 | 驗收 |
|---|---|---|
| DEP-01.1 | 封裝 `web/`、`worker/`、`pyproject.toml`、`uv.lock`、`.python-version`、`infra/boot.sh`、`infra/nginx/`、`infra/systemd/` | 解壓後恰好是這八項 |
| DEP-01.2 | 檔名 `releases/{git short sha}.tar.gz` | 檔名與 `git rev-parse --short HEAD` 相符 |
| DEP-01.3 | 工作目錄有未 commit 的變更時拒絕部署（範本也要和 commit 一致） | 改動一個檔案不 commit，腳本以非零結束碼退出 |
| DEP-01.4 | 上傳到 artifacts bucket | S3-01.4 的驗收通過 |

### DEP-03 環境變數檔 `/etc/cloudtube.env`

| 編號 | 需求 | 驗收 |
|---|---|---|
| DEP-03.1 | 權限 `0600`，擁有者 root | `stat -c '%a %U' /etc/cloudtube.env` 回 `600 root` |
| DEP-03.2 | 包含 contracts.md 第 7 節的全部變數：`AWS_REGION`、`RAW_BUCKET`、`HLS_BUCKET`、`VIDEOS_TABLE`、`SPLIT_QUEUE_URL`、`TRANSCODE_QUEUE_URL`、`COGNITO_USER_POOL_ID`、`COGNITO_CLIENT_ID`、`COGNITO_DOMAIN`、`APP_BASE_URL`、`FLASK_SECRET_KEY`、`CHUNK_SECONDS` | 變數名稱與 contracts.md 完全相同 |
| DEP-03.3 | 值來自 stack 參數與 `Fn::ImportValue`，不寫死在範本中 | `compute.yaml` 中沒有 bucket、佇列或 User Pool 的實際名稱 |
| DEP-03.4 | `APP_BASE_URL` 為 `https://{ALB DNS 名稱}` | 值相符 |
| DEP-03.5 | `CHUNK_SECONDS` 來自 compute 參數 `ChunkSeconds`，預設 120。demo 可用 `CHUNK_SECONDS=30 deploy.sh` 改成 30 | 值與參數相符。2026-12-14 實測：改成 30 後換版約 3 分鐘，新 Worker 的 env 檔為 30，926.5 秒的影片切成 31 段 |
| DEP-03.6 | 不寫入 `AUTH_DISABLED` | 檔案中沒有這個變數 |
| DEP-03.7 | 每個值都不是空字串 | 每一行等號後都有內容 |

### DEP-04 開機流程

取代 DEP-02.8 的第 1 週 user data。

| 編號 | 需求 | 驗收 |
|---|---|---|
| DEP-04.1 | user data 開頭以變數 `ROLE` 標示角色，Web 為 `web`，Worker 為 `worker` | 兩個 Launch Template 的 user data 只有這一行不同 |
| DEP-04.2 | 從 artifacts bucket 下載 stack 參數 `ReleaseKey` 指定的封裝，解壓到 `/opt/cloudtube` | `/opt/cloudtube` 內容與 DEP-01.1 相符 |
| DEP-04.3 | 寫入 DEP-03 的環境變數檔 | DEP-03 的驗收通過 |
| DEP-04.4 | 在 `/opt/cloudtube` 執行 `uv sync --frozen --no-default-groups --group $ROLE`，只裝該角色的依賴（照 `pyproject.toml` 開頭的說明） | `/opt/cloudtube/.venv` 存在。Worker 機器上 `uv pip show flask` 找不到套件 |
| DEP-04.5 | `ROLE=web` 時，產生 NGX-05 的設定，啟動 `nginx` 與 `cloudtube-web` | 兩個服務 `systemctl is-active` 回 active |
| DEP-04.6 | `ROLE=worker` 時，只啟動 `cloudtube-worker` | 該服務 active，nginx 與 `cloudtube-web` 不是 active |
| DEP-04.7 | 任一步失敗就停止，錯誤寫進 `/var/log/cloudtube-boot.log` | 把 `ReleaseKey` 改成不存在的檔案，log 中有下載失敗的訊息，服務沒有啟動 |
| DEP-04.8 | 全部完成後送出 `cfn-signal` 成功訊號，失敗時送失敗訊號 | ASG-05.4 的驗收通過 |
| DEP-04.9 | 開機 5 分鐘內完成 | `/var/log/cloudtube-boot.log` 的開始與結束時間相差不到 5 分鐘 |

### DEP-05 systemd 服務

| 編號 | 需求 | 驗收 |
|---|---|---|
| DEP-05.1 | 服務檔為 `/etc/systemd/system/cloudtube-web.service` 與 `cloudtube-worker.service`，放在 `infra/systemd/` 隨 release 一起部署 | 兩個檔案存在 |
| DEP-05.2 | 以系統使用者 `cloudtube` 執行，不用 root | `ps -o user= -p {主程序 PID}` 回 `cloudtube` |
| DEP-05.3 | `EnvironmentFile=/etc/cloudtube.env`，`WorkingDirectory=/opt/cloudtube` | `systemctl show` 相符 |
| DEP-05.4 | `Restart=always`，`RestartSec=5` | `systemctl show` 相符 |
| DEP-05.5 | `cloudtube-web` 以 gunicorn 啟動 Flask，綁定 `127.0.0.1:8000`，進入點 `web.app:app`（contracts.md 第 7 節） | `curl 127.0.0.1:8000/healthz` 回 200 |
| DEP-05.6 | `cloudtube-worker` 以 `python -m worker` 啟動（contracts.md 第 7 節） | 服務 active，journal 沒有啟動錯誤 |
| DEP-05.7 | 8000 埠只綁在本機 | `ss -ltn` 顯示 `127.0.0.1:8000`，沒有 `0.0.0.0:8000` |
| DEP-05.8 | 程序被殺掉後自動恢復 | `kill -9` 主程序，5 秒後服務恢復 active |

### DEP-06 `FLASK_SECRET_KEY`

| 編號 | 需求 | 驗收 |
|---|---|---|
| DEP-06.1 | 以 `NoEcho` 的 stack 參數 `FlaskSecretKey` 傳入 | `describe-stacks` 的參數值顯示 `****` |
| DEP-06.2 | OPS-01 第一次部署時以 `openssl rand -hex 32` 產生 | 值為 64 個十六進位字元 |
| DEP-06.3 | 之後的部署沿用舊值（`UsePreviousValue`） | 更新 stack 後，已登入的使用者不會被登出 |
| DEP-06.4 | 不寫進 git，不印在腳本輸出中 | `git grep` 與腳本輸出中都找不到這個值 |

## NGX nginx 快取

nginx 跑在每台 Web EC2 上（contracts.md 第 7 節）。

### NGX-01 路由

| 編號 | 需求 | 驗收 |
|---|---|---|
| NGX-01.1 | 監聽 80，為 default server | `nginx -T` 中有 `listen 80 default_server` |
| NGX-01.2 | `/videos/` 開頭的請求交給 NGX-02 | `curl localhost/videos/{存在的 key}` 回 200 |
| NGX-01.3 | 其他請求（含 `/healthz`）轉給 `http://127.0.0.1:8000` | `curl localhost/healthz` 回 200 |
| NGX-01.4 | 轉給 Flask 時帶上 `Host`、`X-Forwarded-For`，`X-Forwarded-Proto` 沿用 ALB 送來的值 | Flask 收到的 `X-Forwarded-Proto` 為 `https` |
| NGX-01.5 | `client_max_body_size 1m`，上傳檔案不經過 nginx | `nginx -T` 相符 |

### NGX-02 S3 代理

| 編號 | 需求 | 驗收 |
|---|---|---|
| NGX-02.1 | `/videos/{path}` 轉給 `https://${HLS_BUCKET}.s3.${AWS_REGION}.amazonaws.com/videos/{path}`，`Host` 標頭設為該網域，只送 `$uri` 不送查詢字串 | 回應內容與 S3 上的物件相同 |
| NGX-02.2 | 不加簽章 | `nginx -T` 中沒有 AWS 憑證或簽章模組 |
| NGX-02.3 | 轉送前清除 `Cookie` 與 `Authorization` 標頭 | 帶 Cookie 請求時 S3 仍回 200（S3 收到 Authorization 會改走簽章驗證而失敗） |
| NGX-02.4 | 回應中移除 S3 的 `x-amz-id-2`、`x-amz-request-id`、`x-amz-version-id`、`x-amz-server-side-encryption`、`x-amz-expiration`、`x-amz-storage-class`（nginx 內建模組不支援萬用字元） | `curl -sI localhost/videos/{key}` 的輸出沒有 `x-amz-` |
| NGX-02.5 | 只接受 `GET` 與 `HEAD` | `curl -X POST localhost/videos/x` 回 405 |
| NGX-02.6 | 以 VPC DNS（`169.254.169.253`）動態解析 S3 網域，解析結果最多保留 60 秒 | `nginx -T` 中有 `resolver 169.254.169.253 valid=60s`，且 `proxy_pass` 使用變數 |

### NGX-03 快取規則

| 編號 | 需求 | 驗收 |
|---|---|---|
| NGX-03.1 | 快取目錄 `/var/cache/nginx/hls`，上限由 NGX-05.2 的 `${CACHE_MAX_SIZE}` 決定，平台預設 5g（**待確認**），閒置 7 天的項目清除 | `proxy_cache_path` 設定相符 |
| NGX-03.2 | 快取 key 只用 `$uri`，查詢字串不影響快取 | `curl localhost/videos/{key}?x=1` 的 `X-Cache-Status` 為 HIT |
| NGX-03.3 | `.ts` 與 `.jpg` 的 200 回應快取 7 天 | 同一個 `.ts` 第二次請求為 HIT |
| NGX-03.4 | `.m3u8` 的 200 回應快取 60 秒（**待確認**） | 第二次請求為 HIT，61 秒後再請求為 EXPIRED 或 MISS |
| NGX-03.5 | 403 與 404 快取 5 秒 | 請求不存在的 key，6 秒後物件上傳完成，再請求回 200 |
| NGX-03.6 | 同一個 key 同時只發一個請求到 S3（`proxy_cache_lock on`） | `nginx -T` 相符 |
| NGX-03.7 | S3 出錯時回傳過期快取（`proxy_cache_use_stale error timeout http_500 http_502 http_503`） | `nginx -T` 相符 |

### NGX-04 快取狀態標頭

| 編號 | 需求 | 驗收 |
|---|---|---|
| NGX-04.1 | 所有 `/videos/` 回應加上 `X-Cache-Status: $upstream_cache_status`，供實驗一計算命中率 | 回應標頭中有 `X-Cache-Status`，值為 HIT、MISS、EXPIRED 等 |
| NGX-04.2 | 非 `/videos/` 的回應不加此標頭 | `curl -sI localhost/healthz` 沒有 `X-Cache-Status` |

### NGX-05 設定檔

| 編號 | 需求 | 驗收 |
|---|---|---|
| NGX-05.1 | 範本放在 `infra/nginx/cloudtube.template.conf` | 檔案存在 |
| NGX-05.2 | 替換變數只有 `${HLS_BUCKET}`、`${AWS_REGION}`、`${CACHE_MAX_SIZE}`，產生時執行 `envsubst '${HLS_BUCKET} ${AWS_REGION} ${CACHE_MAX_SIZE}'`，nginx 自己的 `$` 變數不被替換。D 的實驗在 us-west-2，區域不能寫死 | 產生的設定中 `$uri`、`$upstream_cache_status` 原樣保留 |
| NGX-05.3 | 產生到 `/etc/nginx/conf.d/cloudtube.conf` | 檔案存在 |
| NGX-05.4 | 設定語法正確 | `nginx -t` 通過 |
| NGX-05.5 | D 的實驗環境可以直接使用同一個範本。提案的實驗一快取容量為 225 MB，D 設 `CACHE_MAX_SIZE=225m` 即可 | 只設定這三個變數就能產生可用的設定 |

## LB 負載平衡

### LB-04 HTTPS Listener

| 編號 | 需求 | 驗收 |
|---|---|---|
| LB-04.1 | 443 listener，憑證為 stack 參數 `CertificateArn`，轉發到 `cloudtube-web-tg` | `describe-listeners` 相符 |
| LB-04.2 | SSL policy 為 `ELBSecurityPolicy-TLS13-1-2-2021-06` | `SslPolicy` 相符 |
| LB-04.3 | LB-03.1 改為 301 轉到 HTTPS | `curl -sI http://{ALB DNS}/` 回 301，`Location` 為 https |
| LB-04.4 | 憑證是 OPS-01 產生並匯入 ACM 的自簽憑證，CN 為 ALB 的 DNS 名稱。Cognito 規定 callback 網址除了本機位址以外都必須是 HTTPS，ALB 沒有正式網域，只能用自簽憑證，瀏覽器會顯示一次憑證警告 | `acm describe-certificate` 的 `DomainName` 等於 ALB DNS 名稱 |
| LB-04.5 | 經 HTTPS 可以連到 Web | `curl -k https://{ALB DNS}/healthz` 回 200 |

## ASG 自動擴展

### ASG-03 Worker ASG

| 編號 | 需求 | 驗收 |
|---|---|---|
| ASG-03.1 | 建立 `cloudtube-worker-asg`，使用 `cloudtube-worker-lt` | `describe-auto-scaling-groups` 相符 |
| ASG-03.2 | 子網路為 `cloudtube-private-a` 與 `cloudtube-private-b` | `VPCZoneIdentifier` 相符 |
| ASG-03.3 | Min 1、Max 6，以 stack 參數 `WorkerMinSize`、`WorkerMaxSize` 設定，不寫 `DesiredCapacity`（理由同 ASG-01.3） | Min、Max 相符，部署後 Desired 為 1 |
| ASG-03.4 | 健康檢查類型 EC2 | `HealthCheckType` 為 EC2 |
| ASG-03.5 | 開啟 group metrics collection，至少包含 `GroupInServiceInstances` | `EnabledMetrics` 包含此指標 |
| ASG-03.6 | 所有 ASG 的 Max 加上 Bastion 不超過 Learner Lab 同時執行台數上限（**待確認**上限值） | 合計台數 ≤ 上限 |

### ASG-04 Worker 擴展政策

| 編號 | 需求 | 驗收 |
|---|---|---|
| ASG-04.1 | Target tracking，customized metric 以 metric math 計算 `IF(workers > 0, transcode / workers, transcode)`，避免 0 台時除以 0 | `describe-policies` 的 `CustomizedMetricSpecification.Metrics` 有三個項目 |
| ASG-04.2 | `transcode`：`AWS/SQS` 的 `ApproximateNumberOfMessagesVisible`，`QueueName=cloudtube-transcode`，Average（每分鐘只有一個值，Sum 與 Average 相同） | 設定相符 |
| ASG-04.3 | `workers`：`AWS/AutoScaling` 的 `GroupInServiceInstances`，`AutoScalingGroupName=cloudtube-worker-asg`，Average | 設定相符 |
| ASG-04.4 | 目標值 2（C 依每段轉檔時間提出，見 `worker/docs/infra-handoff.md`） | `TargetValue` 相符 |
| ASG-04.5 | 佇列堆積時擴展 | 上傳真影片（假訊息會被 Worker 直接略過），10 分鐘內 Worker 數量增加。2026-12-13 實測：暫停 Worker 服務後送 20 則訊息，4.6 分鐘由 1 台擴到 6 台。2026-12-14 實測：上傳 15.4 分鐘影片切成 31 段，佇列 06:06 達 29，06:10:51 由 1 台擴到 6 台（約 5 分鐘），新機器 21–41 秒開始接工作，06:12:34 全部完成，上傳到可播放約 9 分鐘 |
| ASG-04.6 | 佇列清空後縮回 | 清空後 30 分鐘內縮回 1 台（縮減警報要 15 個資料點，再加每分鐘縮 1 台，20 分鐘太緊）。2026-12-13 實測：換版結束（期間暫停警報擴縮）後 17 分鐘由 6 台逐步縮回 1 台，從清空算起 22 分鐘。2026-12-14 實測：06:12:34 清空，06:28:58 開始縮（約 16 分鐘），每 1–1.5 分鐘關 1 台，06:33:44 回到 1 台，從清空算起約 21 分鐘 |
| ASG-04.7 | `EstimatedInstanceWarmup` 180 秒：新 Worker 要先下載程式、`uv sync` 才開始接工作 | 設定相符，Launching 到 `Worker 開始` 加 1 分鐘不超過 180。2026-12-14 實測 7 台：21–41 秒，保留充足緩衝 |

Target tracking 自動建立的警報（2026-12-13 從 CloudWatch 讀出，AWS 文件沒有寫明）：擴展為連續 3 個資料點高於目標，縮減為連續 15 個資料點低於目標的 90%（Web 為 CPU 45%，Worker 為 1.8）。

### ASG-05 版本更新

| 編號 | 需求 | 驗收 |
|---|---|---|
| ASG-05.1 | 兩個 ASG 都設 `UpdatePolicy.AutoScalingRollingUpdate` | 範本相符 |
| ASG-05.2 | `MinInstancesInService` 等於該 ASG 的 Min，`MaxBatchSize` 為 1 | 範本相符 |
| ASG-05.3 | ASG 引用 Launch Template 的 `LatestVersionNumber`，改變 `ReleaseKey` 或 `AmiId` 會觸發滾動更新 | 更新參數後 CloudFormation 事件中出現逐台替換 |
| ASG-05.4 | `WaitOnResourceSignals: true`，`PauseTime: PT10M`，新機器送出 DEP-04.8 的成功訊號才算完成 | 故意部署會啟動失敗的版本時，stack 更新失敗並自動回復。2026-12-13 實測：`boot.sh` 插入 `false` 的版本，第一台新 Web 送出失敗訊號後 2 分鐘內回到 `UPDATE_ROLLBACK_COMPLETE`，每秒請求 `/healthz` 60 次皆 200 |
| ASG-05.5 | 更新期間服務不中斷 | 更新 `ReleaseKey` 時每秒請求 `/healthz`，全程回 200。2026-12-13 實測：Web 2 台、Worker 6 台逐台替換共 4.5 分鐘，每 5 秒請求一次，41 次皆 200 |

## CFN 輸出

### CFN-01 Stack 輸出與匯出

| 編號 | 需求 | 驗收 |
|---|---|---|
| CFN-01.1 | `cloudtube-data` 輸出 `RawBucketName`、`HlsBucketName`、`VideosTableName`、`SplitQueueUrl`、`TranscodeQueueUrl`、`UserPoolId`、`UserPoolClientId`、`CognitoDomain`，名稱與 contracts.md 第 7 節完全相同 | `describe-stacks` 查得到這八個輸出 |
| CFN-01.2 | `cloudtube-network` 輸出 `AppBaseUrl`，值為 `https://{ALB DNS 名稱}` | 值相符 |
| CFN-01.3 | `cloudtube-network` 建立的每個資源都匯出，名稱為 `cloudtube-{輸出名稱}`：VPC、四個子網路、IGW、三張路由表、兩個 NAT 與其公有 IP、兩個 Endpoint、四個 SG、Bastion 實例 ID、ALB 的 ARN 與 DNS 名稱、`AppBaseUrl`。路由、路由表關聯與 IGW attachment 只是連接其他資源，不匯出。Bastion 公有 IP 停機再啟動就會改變，只列為輸出、不匯出 | `list-exports` 查得到 23 個 `cloudtube-` 開頭的匯出 |
| CFN-01.4 | `cloudtube-data` 匯出 CFN-01.1 的八個值，供 `compute.yaml` 以 `Fn::ImportValue` 讀取 | `list-exports` 查得到 |

## OPS 腳本

### OPS-00 腳本共通規則

| 編號 | 需求 | 驗收 |
|---|---|---|
| OPS-00.1 | 腳本放在 `infra/scripts/`，以 bash 撰寫 | 檔案存在且可執行 |
| OPS-00.2 | 開頭設 `set -euo pipefail` | 第二行相符 |
| OPS-00.3 | 執行前以 `aws sts get-caller-identity` 確認憑證有效，失敗時提示更新 Learner Lab 憑證 | 憑證過期時輸出提示並以非零結束碼退出 |
| OPS-00.4 | 區域固定為 `us-east-1`，不依賴使用者的預設設定 | 本機預設區域改成 us-west-2 時，資源仍建在 us-east-1 |
| OPS-00.5 | 通過 shellcheck | `shellcheck infra/scripts/*.sh` 沒有錯誤 |

### OPS-01 `deploy.sh`

| 編號 | 需求 | 驗收 |
|---|---|---|
| OPS-01.1 | 建立 S3-01 的 bucket，已存在就略過 | 重複執行不報錯 |
| OPS-01.3 | 部署 `cloudtube-network`，每次以本機目前的對外 IP 設定 `AdminCidr`（家用 IP 會變動） | stack 狀態為完成 |
| OPS-01.4 | 讀取 ALB DNS 名稱，產生自簽憑證並匯入 ACM。已存在且 CN 相符就略過 | 重複執行時 ACM 中只有一張 cloudtube 憑證 |
| OPS-01.5 | 部署 `cloudtube-data` | stack 狀態為完成 |
| OPS-01.6 | 部署 `cloudtube-compute`，傳入 `AmiId`、`ReleaseKey`、`CertificateArn`、`FlaskSecretKey` | stack 狀態為完成 |
| OPS-01.7 | `AmiId` 未指定時，取名稱最新的 `cloudtube-base-*`，一個都沒有就執行 `build-ami.sh` 建立。`ReleaseKey` 未指定時，用目前 HEAD 的 `releases/<commit>.tar.gz`，還沒上傳就依 DEP-01 打包 | 不帶參數執行時，機器跑的是本機 HEAD 的程式 |
| OPS-01.8 | 每一步用 `aws cloudformation deploy`，可以重複執行 | 立即再執行一次，所有 stack 回報沒有變更 |
| OPS-01.9 | 開頭先確認 `AWSServiceRoleForAutoScaling` 存在，不存在就建立。新帳號第一次建立 ASG 時，剛建好的角色還沒同步，會出現 `ServiceLinkedRoleFailure`（2026-12-03 實測） | 在新帳號第一次部署成功 |
| OPS-01.10 | 從空帳號一次建好整個環境 | 在沒有任何 cloudtube 資源的 Learner Lab 帳號執行，結束後 LB-04.5 的驗收通過。2026-12-13 實測：7 分鐘完成。2026-12-14 實測（`teardown.sh --all` 之後，含重建 AMI）：9.5 分鐘完成 |
| OPS-01.11 | 最後部署 `cloudtube-monitoring`，參數用範本預設值 | stack 狀態為完成，CloudWatch 有儀表板 `cloudtube-transcode`。2026-12-14 實測通過，儀表板顯示擴展全程 |

### OPS-02 更新程式（併入 `deploy.sh`）

原本的 `release.sh` 只換程式，會漏掉 network、data 範本的修改，第 3 週併入 `deploy.sh`：commit 後執行 `deploy.sh`，範本與程式一起更新。

| 編號 | 需求 | 驗收 |
|---|---|---|
| OPS-02.1 | 新的 commit 依 DEP-01 打包上傳，`cloudtube-compute` 的 `ReleaseKey` 換成新版，機器逐台換新 | `describe-stacks` 的 `ReleaseKey` 為 HEAD 的檔名。2026-12-14 實測：bucket 有舊版 release 時，仍打包並部署 HEAD（00fe8b9、f0f1702） |
| OPS-02.2 | 換版失敗時自動回滾並印出失敗原因 | 2026-12-13 以 `release.sh` 實測：開機失敗的版本 2 分鐘內回到 `UPDATE_ROLLBACK_COMPLETE`，期間網站正常 |
| OPS-02.3 | 新版程式在 15 分鐘內上線 | 改一行 Flask 程式後執行，15 分鐘內網站顯示新版 |
| OPS-02.4 | 同一個 commit 重跑不更新，正常結束 | 第二次執行時所有 stack 都沒有變更，以 0 結束 |

### OPS-03 `teardown.sh`

| 編號 | 需求 | 驗收 |
|---|---|---|
| OPS-03.1 | 執行前要求輸入帳號 ID 確認，輸入不符就中止 | 輸入錯誤的 ID 時沒有任何資源被刪除 |
| OPS-03.2 | 清空 raw 與 hls 兩個 bucket | 兩個 bucket 沒有任何物件 |
| OPS-03.3 | 依序刪除 `cloudtube-monitoring`、`cloudtube-compute`、`cloudtube-data`、`cloudtube-network`，每個都等到刪除完成 | 四個 stack 狀態為 `DELETE_COMPLETE` |
| OPS-03.4 | 每次都刪除 ACM 中的 cloudtube 憑證（它綁的是已刪除的 ALB 網址）。加上 `--all` 時，也清空並刪除 artifacts bucket，並取消註冊 `cloudtube-base-*` AMI、刪除其 snapshot | 憑證不存在；加 `--all` 時 bucket、AMI、snapshot 也不存在。2026-12-14 實測 `--all`：7 分鐘，AMI、snapshot、bucket、憑證、stack 都不存在 |
| OPS-03.5 | 刪除後不留下計費資源 | EC2、NAT Gateway、ALB、EIP 中都沒有 cloudtube 資源 |

### OPS-04 `env-local.sh`

| 編號 | 需求 | 驗收 |
|---|---|---|
| OPS-04.1 | 讀取 `cloudtube-data` 的輸出，產生 repo 根目錄的 `.env` | 檔案存在 |
| OPS-04.2 | 變數與 DEP-03.2 相同 | 名稱完全相同 |
| OPS-04.3 | `APP_BASE_URL=http://localhost:8000`，`AUTH_DISABLED=1` | 值相符 |
| OPS-04.4 | `FLASK_SECRET_KEY` 產生本機專用的隨機值，不用雲端的值 | 和 stack 參數不同 |
| OPS-04.5 | `.env` 已存在時不覆蓋，除非加上 `--force` | 不加 `--force` 時原檔案不變 |
| OPS-04.6 | B 與 C 可以用這份 `.env` 在本機連上雲端資源 | 本機程式能讀寫 S3、DynamoDB、SQS |

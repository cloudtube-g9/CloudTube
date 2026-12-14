#!/usr/bin/env bash
# 建立實驗專用的 S3 bucket（us-east-1，和平台的 bucket 分開），並限制只有指定的 IP 讀得到。
# 在 AWS CloudShell（us-east-1）執行：
#   bash setup_bucket.sh                          # 只建 bucket，先不開放任何 IP
#   bash setup_bucket.sh 54.1.2.3 54.4.5.6 ...    # 允許這些 IP 讀取（nginx 與壓測機的 Elastic IP）
# 機器換了 IP 就帶新的 IP 清單重跑一次，bucket policy 會整份覆蓋。
#
# 讀取用的是不簽章的 GET，靠 aws:SourceIp 限制來源。條件是固定 IP 的 policy 不算公開，
# 所以 Block Public Access 可以全部保持開啟。
set -euo pipefail
REGION=us-east-1
ACCT=$(aws sts get-caller-identity --query Account --output text)
BUCKET=${BUCKET:-cloudtube-exp-$ACCT}

if aws s3api head-bucket --bucket "$BUCKET" 2>/dev/null; then
  echo "bucket 已存在：$BUCKET"
else
  aws s3api create-bucket --bucket "$BUCKET" --region "$REGION"
  echo "已建立 bucket：$BUCKET"
fi
aws s3api put-public-access-block --bucket "$BUCKET" --public-access-block-configuration \
  BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true

if [ $# -gt 0 ]; then
  ips=$(printf '"%s/32",' "$@")
  aws s3api put-bucket-policy --bucket "$BUCKET" --policy "{
    \"Version\": \"2012-10-17\",
    \"Statement\": [{
      \"Sid\": \"ExperimentMachinesRead\",
      \"Effect\": \"Allow\",
      \"Principal\": \"*\",
      \"Action\": \"s3:GetObject\",
      \"Resource\": \"arn:aws:s3:::$BUCKET/*\",
      \"Condition\": {\"IpAddress\": {\"aws:SourceIp\": [${ips%,}]}}
    }]
  }"
  echo "允許讀取的 IP：$*"
fi

echo
echo "BUCKET=$BUCKET"
echo "S3_URL=https://$BUCKET.s3.$REGION.amazonaws.com"

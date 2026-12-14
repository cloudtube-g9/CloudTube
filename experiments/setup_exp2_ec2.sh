#!/usr/bin/env bash
# 實驗二多開 2 台 nginx（exp-nginx-2、exp-nginx-3）和 2 台壓測機（exp-loadgen-2、exp-loadgen-3），
# 並更新 bucket policy。在 AWS CloudShell 執行（要先跑過 setup_ec2.sh）：
#   bash setup_exp2_ec2.sh            # 開機器（已經有的就不再開）＋更新 bucket policy
#   REFRESH_ONLY=1 bash setup_exp2_ec2.sh   # 只更新 bucket policy
#
# Learner Lab 每區最多 5 個 Elastic IP，6 台不夠分，所以新開的 4 台用自動分配的公開 IP。
# 這些 IP 在機器停止再開機後會變，所以每次 Start Lab、開機後都要用 REFRESH_ONLY=1 再跑一次，
# 把所有實驗機器目前的公開 IP 寫進 bucket policy。
set -euo pipefail
export AWS_REGION=us-west-2
ACCT=$(aws sts get-caller-identity --query Account --output text)
BUCKET=${BUCKET:-cloudtube-exp-$ACCT}
SG=$(aws ec2 describe-security-groups --group-names exp-sg --query 'SecurityGroups[0].GroupId' --output text)

if [ -z "${REFRESH_ONLY:-}" ]; then
  # 實驗二多了 Locust master / worker（5557）和路由 API（8080），SG 內全部 TCP 互通
  aws ec2 authorize-security-group-ingress --group-id "$SG" --ip-permissions \
    "IpProtocol=tcp,FromPort=0,ToPort=65535,UserIdGroupPairs=[{GroupId=$SG}]" >/dev/null 2>&1 || true

  # 和第一台放同一個子網路
  ref=$(aws ec2 describe-instances --filters Name=tag:Name,Values=exp-nginx \
    Name=instance-state-name,Values=running,stopped \
    --query 'Reservations[0].Instances[0].[SubnetId,ImageId]' --output text)
  read -r SUBNET AMI <<<"$ref"
  new=()
  for name in exp-nginx-2 exp-nginx-3 exp-loadgen-2 exp-loadgen-3; do
    exists=$(aws ec2 describe-instances --filters Name=tag:Name,Values=$name \
      Name=instance-state-name,Values=pending,running,stopping,stopped \
      --query 'length(Reservations)' --output text)
    if [ "$exists" != "0" ]; then echo "$name 已存在"; continue; fi
    new+=("$(aws ec2 run-instances --image-id "$AMI" --instance-type c5.large --key-name vockey \
      --subnet-id "$SUBNET" --security-group-ids "$SG" --iam-instance-profile Name=LabInstanceProfile \
      --associate-public-ip-address \
      --tag-specifications "ResourceType=instance,Tags=[{Key=Name,Value=$name}]" \
      --query 'Instances[0].InstanceId' --output text)")
    echo "已開 $name"
  done
  if [ ${#new[@]} -gt 0 ]; then
    echo "等機器開好..."
    aws ec2 wait instance-running --instance-ids "${new[@]}"
  fi
fi

# 所有實驗機器目前的公開 IP 寫進 bucket policy
mapfile -t IPS < <(aws ec2 describe-instances \
  --filters "Name=tag:Name,Values=exp-*" Name=instance-state-name,Values=running \
  --query 'Reservations[].Instances[].PublicIpAddress' --output text | tr '\t' '\n')
BUCKET=$BUCKET AWS_REGION=us-east-1 bash "$(dirname "$0")/setup_bucket.sh" "${IPS[@]}"

aws ec2 describe-instances --filters "Name=tag:Name,Values=exp-*" \
  Name=instance-state-name,Values=pending,running,stopping,stopped --output table --query \
  'sort_by(Reservations[].Instances[], &Tags[?Key==`Name`]|[0].Value)[].[Tags[?Key==`Name`]|[0].Value,State.Name,PublicIpAddress,PrivateIpAddress]'

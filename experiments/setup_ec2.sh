#!/usr/bin/env bash
# 在 us-west-2 開實驗用的兩台 EC2（exp-nginx、exp-loadgen-1），配 Elastic IP，
# 並把兩台的 IP 寫進實驗 bucket 的 policy。在 AWS CloudShell 執行：
#   MYIP=自己電腦的公開IP bash setup_ec2.sh
# MYIP 是要 SSH 進機器的電腦（可以用 curl https://checkip.amazonaws.com 查）。
# 需要先跑過 setup_bucket.sh。只能跑一次；要重來先到 Console 刪掉兩台機器、Elastic IP 和 exp-sg。
set -euo pipefail
: "${MYIP:?請設定 MYIP，例如 MYIP=140.115.1.2 bash setup_ec2.sh}"
export AWS_REGION=us-west-2
ACCT=$(aws sts get-caller-identity --query Account --output text)
BUCKET=${BUCKET:-cloudtube-exp-$ACCT}

# Learner Lab 只在 us-east-1 有 vockey，把同一把公鑰匯入 us-west-2，兩區都用 labsuser.pem 登入
if ! aws ec2 describe-key-pairs --key-names vockey >/dev/null 2>&1; then
  pub=$(aws ec2 describe-key-pairs --region us-east-1 --key-names vockey --include-public-key \
    --query 'KeyPairs[0].PublicKey' --output text)
  aws ec2 import-key-pair --key-name vockey --public-key-material "$(echo "$pub" | base64 -w0)" >/dev/null
  echo "已把 vockey 匯入 us-west-2"
fi

AMI=$(aws ssm get-parameter \
  --name /aws/service/canonical/ubuntu/server/24.04/stable/current/amd64/hvm/ebs-gp3/ami-id \
  --query Parameter.Value --output text)
VPC=$(aws ec2 describe-vpcs --filters Name=isDefault,Values=true --query 'Vpcs[0].VpcId' --output text)
# 兩台放同一個子網路（同一個可用區）
SUBNET=$(aws ec2 describe-subnets --filters Name=vpc-id,Values="$VPC" Name=default-for-az,Values=true \
  --query 'sort_by(Subnets,&AvailabilityZone)[0].SubnetId' --output text)

# 22：自己的電腦；22、443：同一個 SG 內互連（壓測機 SSH 到 nginx 清快取、向 nginx 要片段）
SG=$(aws ec2 create-security-group --group-name exp-sg --description "CloudTube experiments" \
  --vpc-id "$VPC" --query GroupId --output text)
aws ec2 authorize-security-group-ingress --group-id "$SG" --protocol tcp --port 22 \
  --cidr "$MYIP/32" >/dev/null
aws ec2 authorize-security-group-ingress --group-id "$SG" --ip-permissions \
  "IpProtocol=tcp,FromPort=22,ToPort=22,UserIdGroupPairs=[{GroupId=$SG}]" \
  "IpProtocol=tcp,FromPort=443,ToPort=443,UserIdGroupPairs=[{GroupId=$SG}]" >/dev/null

launch() {  # $1=名稱 $2=硬碟 GB
  aws ec2 run-instances --image-id "$AMI" --instance-type c5.large --key-name vockey \
    --subnet-id "$SUBNET" --security-group-ids "$SG" --iam-instance-profile Name=LabInstanceProfile \
    --block-device-mappings "DeviceName=/dev/sda1,Ebs={VolumeSize=$2,VolumeType=gp3}" \
    --tag-specifications "ResourceType=instance,Tags=[{Key=Name,Value=$1}]" \
    --query 'Instances[0].InstanceId' --output text
}
NGINX_ID=$(launch exp-nginx 8)
LOAD_ID=$(launch exp-loadgen-1 20)  # 要放 50 部影片
echo "等機器開好..."
aws ec2 wait instance-running --instance-ids "$NGINX_ID" "$LOAD_ID"

# Elastic IP：bucket 用 IP 判斷誰能讀，機器停止再開機 IP 不能變
IPS=()
for id in "$NGINX_ID" "$LOAD_ID"; do
  alloc=$(aws ec2 allocate-address --query AllocationId --output text)
  aws ec2 associate-address --instance-id "$id" --allocation-id "$alloc" >/dev/null
  IPS+=("$(aws ec2 describe-addresses --allocation-ids "$alloc" \
    --query 'Addresses[0].PublicIp' --output text)")
done
BUCKET=$BUCKET AWS_REGION=us-east-1 bash "$(dirname "$0")/setup_bucket.sh" "${IPS[@]}"

aws ec2 describe-instances --instance-ids "$NGINX_ID" "$LOAD_ID" --output table --query \
  'Reservations[].Instances[].[Tags[?Key==`Name`]|[0].Value,PublicIpAddress,PrivateIpAddress,Placement.AvailabilityZone]'

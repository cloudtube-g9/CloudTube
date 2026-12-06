#!/usr/bin/env bash
# 組員 C 開發用：在自己的 Learner Lab 建立 Worker 需要的 AWS 資源（正式環境由組員 A 的 infra/ 範本建立）。
# 在 AWS CloudShell（us-east-1）執行：bash dev-setup.sh
# 名稱、路徑、欄位都依 docs/contracts.md，只是前綴預設 cloudtube-dev（避免和 A 的 stack 撞名）；
# PREFIX=cloudtube bash dev-setup.sh 會建出和約定完全相同的名稱。
# 會建立：raw / hls 兩個 S3 bucket、split / transcode 佇列與各自的 DLQ、DynamoDB 表、S3 → SQS 事件通知。
# 最後輸出 cloudtube.env，複製到 Worker EC2 的 /etc/cloudtube.env。
set -euo pipefail
REGION=${AWS_REGION:-us-east-1}
P=${PREFIX:-cloudtube-dev}
ACCT=$(aws sts get-caller-identity --query Account --output text)
RAW=$P-raw-$ACCT
HLS=$P-hls-$ACCT
TABLE=$P-videos

echo "== S3"
for B in "$RAW" "$HLS"; do
  aws s3api head-bucket --bucket "$B" 2>/dev/null || aws s3api create-bucket --bucket "$B" --region "$REGION"
  aws s3api put-public-access-block --bucket "$B" --public-access-block-configuration \
    BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true
done
# 中繼分段 chunks/ 轉完就沒用了，1 天後自動刪除（原始檔 uploads/ 由 Web 刪影片時一起刪）
aws s3api put-bucket-lifecycle-configuration --bucket "$RAW" --lifecycle-configuration '{"Rules":[
 {"ID":"chunks-1d","Status":"Enabled","Filter":{"Prefix":"chunks/"},"Expiration":{"Days":1}}]}'
# 瀏覽器直傳需要 CORS（B 的預簽章 PUT）
aws s3api put-bucket-cors --bucket "$RAW" --cors-configuration '{"CORSRules":[
 {"AllowedMethods":["PUT"],"AllowedOrigins":["*"],"AllowedHeaders":["*"],"ExposeHeaders":["ETag"],"MaxAgeSeconds":3000}]}'

echo "== SQS"
mkq() {  # $1=名稱 $2=DLQ ARN 或空字串 → 輸出佇列 URL
  local attrs
  if [ -z "$2" ]; then
    attrs='{"MessageRetentionPeriod":"1209600"}'
  else
    attrs=$(jq -nc --arg arn "$2" '{VisibilityTimeout:"600",ReceiveMessageWaitTimeSeconds:"20",
      RedrivePolicy:({deadLetterTargetArn:$arn,maxReceiveCount:"3"}|tojson)}')
  fi
  aws sqs create-queue --queue-name "$1" --attributes "$attrs" --query QueueUrl --output text
}
arn_of() { aws sqs get-queue-attributes --queue-url "$1" --attribute-names QueueArn --query Attributes.QueueArn --output text; }

SPLIT_DLQ_URL=$(mkq "$P-split-dlq" "");  SPLIT_DLQ_ARN=$(arn_of "$SPLIT_DLQ_URL")
TRANSCODE_DLQ_URL=$(mkq "$P-transcode-dlq" "");  TRANSCODE_DLQ_ARN=$(arn_of "$TRANSCODE_DLQ_URL")
SPLIT_URL=$(mkq "$P-split" "$SPLIT_DLQ_ARN"); SPLIT_ARN=$(arn_of "$SPLIT_URL")
TRANSCODE_URL=$(mkq "$P-transcode" "$TRANSCODE_DLQ_ARN")

# 允許 raw bucket 把事件送進切割佇列
POLICY=$(jq -nc --arg q "$SPLIT_ARN" --arg b "arn:aws:s3:::$RAW" --arg a "$ACCT" '{Version:"2012-10-17",Statement:[{
  Effect:"Allow",Principal:{Service:"s3.amazonaws.com"},Action:"sqs:SendMessage",Resource:$q,
  Condition:{ArnLike:{"aws:SourceArn":$b},StringEquals:{"aws:SourceAccount":$a}}}]}')
aws sqs set-queue-attributes --queue-url "$SPLIT_URL" --attributes "$(jq -nc --arg p "$POLICY" '{Policy:$p}')"

echo "== S3 事件通知 uploads/ → split 佇列"
aws s3api put-bucket-notification-configuration --bucket "$RAW" --notification-configuration "$(jq -nc --arg q "$SPLIT_ARN" \
  '{QueueConfigurations:[{QueueArn:$q,Events:["s3:ObjectCreated:*"],Filter:{Key:{FilterRules:[{Name:"prefix",Value:"uploads/"}]}}}]}')"

echo "== DynamoDB（主鍵 video_id，contracts.md 第 4 節）"
aws dynamodb describe-table --table-name "$TABLE" >/dev/null 2>&1 || aws dynamodb create-table --table-name "$TABLE" \
  --attribute-definitions AttributeName=video_id,AttributeType=S --key-schema AttributeName=video_id,KeyType=HASH \
  --billing-mode PAY_PER_REQUEST >/dev/null

# 變數名稱依 contracts.md 第 7 節（SPLIT_DLQ_URL / TRANSCODE_DLQ_URL 是 C 的提議）
cat > cloudtube.env <<ENV
AWS_REGION=$REGION
RAW_BUCKET=$RAW
HLS_BUCKET=$HLS
VIDEOS_TABLE=$TABLE
SPLIT_QUEUE_URL=$SPLIT_URL
TRANSCODE_QUEUE_URL=$TRANSCODE_URL
SPLIT_DLQ_URL=$SPLIT_DLQ_URL
TRANSCODE_DLQ_URL=$TRANSCODE_DLQ_URL
CHUNK_SECONDS=120
ENV
echo "== 完成，cloudtube.env："; cat cloudtube.env

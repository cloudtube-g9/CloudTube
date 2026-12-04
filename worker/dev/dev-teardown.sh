#!/usr/bin/env bash
# 刪除 dev-setup.sh 建立的資源（省 Learner Lab 額度）。EC2 / AMI / ASG 請在主控台另外刪。
# PREFIX 要和建立時相同；舊版腳本建的資源用 PREFIX=ct-dev bash dev-teardown.sh 刪。
set -uo pipefail
P=${PREFIX:-cloudtube-dev}
ACCT=$(aws sts get-caller-identity --query Account --output text)
for B in "$P-raw-$ACCT" "$P-hls-$ACCT"; do aws s3 rb "s3://$B" --force; done
# chunk / chunk-dlq 是舊版的佇列名稱，一起清掉
for Q in split transcode split-dlq transcode-dlq chunk chunk-dlq; do
  U=$(aws sqs get-queue-url --queue-name "$P-$Q" --query QueueUrl --output text 2>/dev/null) && aws sqs delete-queue --queue-url "$U"
done
aws dynamodb delete-table --table-name "$P-videos" >/dev/null
echo done

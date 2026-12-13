#!/usr/bin/env bash
# 組員 C 擴展測試用：一次丟 N 支影片進 pipeline，觀察 Worker ASG 自動擴展（worker/docs/autoscaling-guide.md）。
# 在 AWS CloudShell（us-east-1）執行：
#   COUNT=4 SRC=incoming/test2.mp4 bash load-test.sh
# 影片先用 S3 主控台傳到 raw bucket 的 incoming/（不會觸發轉檔），這裡只做 S3 內部複製，不經過 CloudShell 硬碟。
# 每支影片：建立 UPLOADING 項目（代替 Web 的 POST /api/uploads）→ 複製到 uploads/{video_id}/source（觸發 S3 事件）。
# 會把這次的 video_id 寫到 load-test-<時間>.txt，用 STATUS=load-test-<時間>.txt bash load-test.sh 查進度。
set -euo pipefail
P=${PREFIX:-cloudtube-dev}
ACCT=$(aws sts get-caller-identity --query Account --output text)
RAW=$P-raw-$ACCT
TABLE=$P-videos

status() {  # $1=video_id 清單檔
  printf '%-38s %-11s %s\n' video_id status 進度
  while read -r vid; do
    # shellcheck disable=SC2016  # `[]` 是 JMESPath 字面值，不是 shell
    aws dynamodb get-item --table-name "$TABLE" --key '{"video_id":{"S":"'"$vid"'"}}' \
      --query 'Item.[status.S, total_chunks.N, length(done_chunks.NS || `[]`), error.S]' --output text </dev/null |
      { read -r st total ndone err
        printf '%-38s %-11s %s/%s %s\n' "$vid" "$st" "$ndone" "${total/None/-}" "${err/None/}"; }
  done <"$1"
}

if [ -n "${STATUS:-}" ]; then
  status "$STATUS"
  exit 0
fi

COUNT=${COUNT:-4}
SRC=${SRC:-incoming/test2.mp4}
aws s3api head-object --bucket "$RAW" --key "$SRC" >/dev/null ||
  { echo "找不到 s3://$RAW/$SRC，先用 S3 主控台上傳到 incoming/" >&2; exit 1; }

LIST=load-test-$(date -u +%Y%m%dT%H%M%SZ).txt
for i in $(seq 1 "$COUNT"); do
  VID=$(cat /proc/sys/kernel/random/uuid)
  NOW=$(date -u +%Y-%m-%dT%H:%M:%SZ)
  aws dynamodb put-item --table-name "$TABLE" --item '{"video_id":{"S":"'"$VID"'"},"title":{"S":"load-'"$i"'"},"owner_sub":{"S":"dev"},"size_bytes":{"N":"0"},"created_at":{"S":"'"$NOW"'"},"status":{"S":"UPLOADING"},"views":{"N":"0"}}'
  aws s3 cp "s3://$RAW/$SRC" "s3://$RAW/uploads/$VID/source" --only-show-errors
  echo "$VID" >>"$LIST"
  echo "[$i/$COUNT] $VID"
done
echo "已送出 $COUNT 支影片，清單在 $LIST"
echo "查進度：STATUS=$LIST PREFIX=$P bash load-test.sh"

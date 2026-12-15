#!/usr/bin/env bash
# 實驗一：S3 vs 快取的讀取速度。在壓測機上、repo 根目錄執行：
#   S3_URL=https://BUCKET.s3.us-east-1.amazonaws.com \
#   NGINX_URL=https://10.0.1.23 NGINX_SSH=ubuntu@10.0.1.23 \
#   SEG_BYTES=2250000 bash experiments/run_exp1.sh
#
# 依序交錯跑 4 輪，每輪 10 分鐘、50 位觀眾、同一個亂數種子：
#   s3            觀眾直接讀 S3
#   nginx50       nginx 快取容量 50 段（約 112.5 MB，放得下 5 部）
#   nginx100      100 段（約 225 MB，10 部）
#   nginx200      200 段（約 450 MB，20 部）
# 每輪 nginx 開始前會用 ssh 清空快取並設定容量，所以壓測機要能 ssh 到 nginx（金鑰放 ~/.ssh/）。
# SEG_BYTES 用 gen_videos.py 最後印出的平均每段大小，快取容量才會剛好是 50 / 100 / 200 段。
#
# 可調：ORDER（要跑哪幾輪）、DURATION、USERS、SEED、TAG（結果檔名前綴，預設日期時間）
set -euo pipefail
export PATH="$HOME/.local/bin:$PATH"  # uv 裝在這裡，非互動的 SSH 不一定有
: "${S3_URL:?請設定 S3_URL}" "${NGINX_URL:?請設定 NGINX_URL}" "${NGINX_SSH:?請設定 NGINX_SSH}"
SEG_BYTES=${SEG_BYTES:-2250000}
ORDER=${ORDER:-"s3 nginx50 nginx100 nginx200"}
DURATION=${DURATION:-10m}
USERS=${USERS:-50}
SEED=${SEED:-42}
TAG=${TAG:-exp1_$(date +%m%d_%H%M)}
COOLDOWN=${COOLDOWN:-30}
cd "$(dirname "$0")"
RAW=results/raw
mkdir -p "$RAW"

run() {  # $1=組別 $2=host
  local run="${TAG}_$1"
  echo "== $(date +%T) 開始 $run（$2）"
  echo "$run,start,$(date +%s)" >>"$RAW/${TAG}_runs.csv"
  # 有請求失敗時 Locust 回傳 1；照樣跑下一輪，失敗數看 CSV 的 error 欄
  EXP_RUN=$run EXP_SEED=$SEED uv run locust -f locustfile.py --headless \
    -u "$USERS" -r "$USERS" -t "$DURATION" --host "$2" \
    --stop-timeout 10 --only-summary --csv "$RAW/$run" ||
    echo "== 警告：$run 有請求失敗，看 $RAW/${run}_failures.csv"
  echo "$run,end,$(date +%s)" >>"$RAW/${TAG}_runs.csv"
}

first=1
for group in $ORDER; do
  [ $first -eq 1 ] || sleep "$COOLDOWN"
  first=0
  case $group in
    s3) run s3 "$S3_URL" ;;
    nginx*)
      segments=${group#nginx}
      size="$(( (segments * SEG_BYTES + 1023) / 1024 ))k"
      ssh -o StrictHostKeyChecking=accept-new "$NGINX_SSH" sudo exp-set-cache "$size"
      run "$group" "$NGINX_URL"
      ;;
    *) echo "不認得的組別：$group" >&2; exit 1 ;;
  esac
done

# 把 nginx 的流量紀錄與存取紀錄也抓回來，分析時依 runs.csv 的時間切段
scp -q "$NGINX_SSH:/var/log/exp-netmon.csv" "$RAW/${TAG}_netmon.csv" || true
scp -q "$NGINX_SSH:/var/log/nginx/exp_access.log" "$RAW/${TAG}_nginx_access.log" || true
echo "== 完成，結果在 experiments/$RAW/${TAG}_*"

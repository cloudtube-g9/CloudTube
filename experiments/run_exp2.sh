#!/usr/bin/env bash
# 實驗二：快取台數與觀眾人數。在 exp-loadgen-1 上、repo 根目錄執行：
#   S3_URL=https://BUCKET.s3.us-east-1.amazonaws.com \
#   NGINX_IPS="172.31.0.1 172.31.0.2 172.31.0.3" \
#   LOADGEN_IPS="172.31.0.11 172.31.0.12 172.31.0.13" \
#   SEG_BYTES=2324175 PART=1 bash experiments/run_exp2.sh
#
# NGINX_IPS、LOADGEN_IPS 都是私有 IP；LOADGEN_IPS 第一個是這台自己（跑 Locust master 和路由 API）。
# 每台壓測機都跑一個 Locust worker，觀眾平均分到三台。這台要能 SSH 到其他所有機器。
#
# 共 30 輪，每輪 10 分鐘（提案 5.3）：
#   每個人數（50、100、200、300、400）：
#     none（全部讀 S3）
#     1 台快取（1 台時兩種分法相同，只跑 video）
#     2 台快取 × random、video
#     3 台快取 × random、video
# 30 輪約 5.5 小時，分兩次跑：PART=1 跑前 15 輪、PART=2 跑後 15 輪、PART=all 全部。
# 每輪開始前清空所有快取、重設路由 API 計數；每台 nginx 送出頻寬限制在 LIMIT（預設 300mbit）。
#
# 可調：USERS_LIST、DURATION、SEED、TAG、LIMIT、CACHE_SEGMENTS（每台快取容量，預設 100 段，同實驗一）
set -euo pipefail
export PATH="$HOME/.local/bin:$PATH"
: "${S3_URL:?請設定 S3_URL}" "${NGINX_IPS:?請設定 NGINX_IPS}" "${LOADGEN_IPS:?請設定 LOADGEN_IPS}"
SEG_BYTES=${SEG_BYTES:-2250000}
USERS_LIST=${USERS_LIST:-"50 100 200 300 400"}
DURATION=${DURATION:-10m}
SEED=${SEED:-42}
LIMIT=${LIMIT:-300mbit}
CACHE_SEGMENTS=${CACHE_SEGMENTS:-100}
PART=${PART:-all}
TAG=${TAG:-exp2_$(date +%m%d_%H%M)}
COOLDOWN=${COOLDOWN:-30}
ROUTER_PORT=8080

read -r -a NGINX <<<"$NGINX_IPS"
read -r -a LOADGEN <<<"$LOADGEN_IPS"
MASTER=${LOADGEN[0]}
cd "$(dirname "$0")"
RAW=results/raw
mkdir -p "$RAW"
SSH=(ssh -o StrictHostKeyChecking=accept-new -o BatchMode=yes)
size="$(( (CACHE_SEGMENTS * SEG_BYTES + 1023) / 1024 ))k"

# 所有輪次：人數 模式 台數
ROUNDS=()
for users in $USERS_LIST; do
  ROUNDS+=("$users none 0" "$users video 1")
  for n in 2 3; do ROUNDS+=("$users random $n" "$users video $n"); done
done
half=$(( (${#ROUNDS[@]} + 1) / 2 ))
case $PART in
  1) ROUNDS=("${ROUNDS[@]:0:$half}") ;;
  2) ROUNDS=("${ROUNDS[@]:$half}") ;;
  all) ;;
  *) echo "PART 要是 1、2 或 all" >&2; exit 1 ;;
esac
# SKIP、MAX：只跑這部分的一段（例如 Lab 時間不夠時 MAX=13，剩下的下次用 SKIP=13 補）
ROUNDS=("${ROUNDS[@]:${SKIP:-0}:${MAX:-999}}")
echo "== 共 ${#ROUNDS[@]} 輪，每輪 $DURATION"

echo "== 設定 nginx 頻寬上限 $LIMIT"
for ip in "${NGINX[@]}"; do "${SSH[@]}" "ubuntu@$ip" sudo exp-bwlimit "$LIMIT"; done

echo "== 啟動路由 API"
pkill -f "flask --app router.py" 2>/dev/null || true
caches=$(printf 'https://%s,' "${NGINX[@]}")
# 每台能服務幾人：頻寬上限 ÷ 每位觀眾的實際位元率（用實際的平均片段大小，300 Mbps 約 96 人）
CAPACITY=$(( ${LIMIT%mbit} * 1000000 * 6 / (SEG_BYTES * 8) ))
echo "== 每台快取上限 $CAPACITY 人"
(CACHES=${caches%,} S3_URL=$S3_URL CAPACITY=$CAPACITY \
  nohup uv run flask --app router.py run --host 0.0.0.0 --port $ROUTER_PORT \
  >"$RAW/${TAG}_router.log" 2>&1 &)
for _ in $(seq 30); do curl -sf "http://localhost:$ROUTER_PORT/stats" >/dev/null && break; sleep 1; done
ROUTER=http://$MASTER:$ROUTER_PORT

run() {  # $1=人數 $2=模式 $3=台數
  local users=$1 mode=$2 n=$3 run="${TAG}_u$1_$2_c$3"
  for ip in "${NGINX[@]}"; do "${SSH[@]}" "ubuntu@$ip" sudo exp-set-cache "$size" >/dev/null; done
  curl -sf -X POST "http://localhost:$ROUTER_PORT/config" -H 'Content-Type: application/json' \
    -d "{\"mode\":\"$mode\",\"caches\":$n,\"seed\":$SEED}" >/dev/null

  echo "== $(date +%T) 開始 $run"
  echo "$run,start,$(date +%s)" >>"$RAW/${TAG}_runs.csv"
  local env="EXP_RUN=$run EXP_SEED=$SEED EXP_ROUTER=$ROUTER"
  for ip in "${LOADGEN[@]}"; do
    # 上一輪的 worker 若還沒結束先停掉，免得連到這一輪的 master。
    # 要和下面的啟動分開送：同一行的話，pkill 會比對到這行指令自己，連自己一起砍掉
    "${SSH[@]}" "ubuntu@$ip" "pkill -f '[l]ocust.*--worker'" || true
    # 只把 worker 放到背景、輸出全部導走，SSH 才會馬上回來（不然會等 worker 結束，而 worker 在等 master）
    "${SSH[@]}" -n "ubuntu@$ip" "cd ~/CloudTube/experiments && { $env PATH=\$HOME/.local/bin:\$PATH \
      nohup uv run locust -f locustfile.py --worker --master-host $MASTER \
      >/tmp/locust-worker.log 2>&1 </dev/null & }"
  done
  env EXP_RUN="$run" EXP_SEED="$SEED" EXP_ROUTER="$ROUTER" uv run locust -f locustfile.py \
    --master --headless --expect-workers ${#LOADGEN[@]} -u "$users" -r "$users" -t "$DURATION" \
    --host "$S3_URL" --stop-timeout 10 --only-summary --csv "$RAW/$run" ||
    echo "== 警告：$run 有請求失敗，看 $RAW/${run}_failures.csv"
  echo "$run,end,$(date +%s)" >>"$RAW/${TAG}_runs.csv"
  curl -sf "http://localhost:$ROUTER_PORT/stats" >"$RAW/${run}_router_stats.json" || true
}

first=1
for r in "${ROUNDS[@]}"; do
  [ $first -eq 1 ] || sleep "$COOLDOWN"
  first=0
  read -r users mode n <<<"$r"
  run "$users" "$mode" "$n"
done

pkill -f "flask --app router.py" 2>/dev/null || true
for ip in "${NGINX[@]}"; do "${SSH[@]}" "ubuntu@$ip" sudo exp-bwlimit off >/dev/null; done
echo "== 收集各台的紀錄"
# 等 worker 都結束、紀錄寫進檔案再複製，不然最後一輪會收到空檔
for ip in "${LOADGEN[@]}"; do
  for _ in $(seq 30); do
    "${SSH[@]}" -n "ubuntu@$ip" "pgrep -f '[l]ocust.*--worker' >/dev/null" || break
    sleep 2
  done
done
for ip in "${LOADGEN[@]:1}"; do
  scp -q -o BatchMode=yes "ubuntu@$ip:CloudTube/experiments/$RAW/${TAG}_*" "$RAW/" || true
done
for i in "${!NGINX[@]}"; do
  scp -q -o BatchMode=yes "ubuntu@${NGINX[$i]}:/var/log/exp-netmon.csv" "$RAW/${TAG}_netmon_nginx$i.csv" || true
  mkdir -p "$RAW/${TAG}_nginx$i"
  scp -q -o BatchMode=yes "ubuntu@${NGINX[$i]}:/var/log/nginx/exp_access.log*" "$RAW/${TAG}_nginx$i/" || true
done
echo "== 完成，結果在 experiments/$RAW/${TAG}_*"

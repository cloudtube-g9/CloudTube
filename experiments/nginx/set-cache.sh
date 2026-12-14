#!/usr/bin/env bash
# 改 nginx 快取容量並清空快取。每輪實驗開始前執行，讓快取從空的開始。
#   sudo exp-set-cache 219727k
# 容量寫法同 nginx max_size（k / m / g），exp_common.cache_size_for_segments() 可以換算。
set -euo pipefail
SIZE=${1:?用法：exp-set-cache SIZE，例如 219727k}
[[ $SIZE =~ ^[0-9]+[kKmMgG]?$ ]] || { echo "容量格式不對：$SIZE" >&2; exit 1; }

sed -i -E "s/max_size=[0-9]+[kKmMgG]?/max_size=$SIZE/" /etc/nginx/conf.d/exp.conf
nginx -t -q
systemctl stop nginx
find /var/cache/nginx/exp -mindepth 1 -delete
systemctl start nginx
# 確認真的能回應再回報成功（nginx 啟動失敗時 systemd 會重試）
for _ in $(seq 30); do
  curl -skf https://localhost/healthz >/dev/null && { echo "快取已清空，max_size=$SIZE"; exit 0; }
  sleep 2
done
echo "nginx 60 秒內沒有恢復：systemctl status nginx" >&2
exit 1

#!/usr/bin/env bash
# 把一台 Ubuntu 24.04 EC2（us-west-2）裝成實驗用的 nginx 快取節點。以 root 執行：
#   sudo bash install.sh BUCKET [CACHE_SIZE]
# CACHE_SIZE 是 nginx max_size 的寫法，預設 219727k（100 段 × 2.25 MB = 225 MB）。
# 可以整段放進 EC2 user-data，見 experiments/README.md。
#
# 裝好後：
#   exp-set-cache SIZE      改快取容量並清空快取（每輪實驗開始前用）
#   exp-bwlimit 300mbit     限制送出頻寬（實驗二）；exp-bwlimit off 取消
#   /var/log/exp-netmon.csv 每秒一筆網卡流量，由 exp-netmon 服務持續記錄
#   /var/log/nginx/exp_access.log 每個請求一行，含 HIT / MISS
set -euxo pipefail
BUCKET=${1:?用法：install.sh BUCKET [CACHE_SIZE]}
CACHE_SIZE=${2:-219727k}
S3_HOST=$BUCKET.s3.us-east-1.amazonaws.com
HERE=$(cd "$(dirname "$0")" && pwd)

export DEBIAN_FRONTEND=noninteractive
apt-get -o DPkg::Lock::Timeout=600 update
apt-get -o DPkg::Lock::Timeout=600 install -y nginx python3 openssl

# 關掉自動更新：12/15 實驗一跑到一半，unattended-upgrades 更新 libc 時重啟了 nginx，
# 重啟那一刻 DNS 查不到 S3，nginx 啟動失敗，整輪請求都被拒絕
systemctl disable --now unattended-upgrades apt-daily.timer apt-daily-upgrade.timer || true

# nginx 意外停掉時 5 秒後自動重啟（啟動時查不到 S3 也會一直重試）
mkdir -p /etc/systemd/system/nginx.service.d
cat >/etc/systemd/system/nginx.service.d/restart.conf <<'EOF'
[Unit]
StartLimitIntervalSec=0

[Service]
Restart=on-failure
RestartSec=5
EOF

# 觀眾到 nginx 走 HTTPS，用自簽憑證（壓測機不驗證憑證）
if [ ! -f /etc/nginx/exp.crt ]; then
  openssl req -x509 -nodes -newkey rsa:2048 -days 60 -subj /CN=exp-cache \
    -keyout /etc/nginx/exp.key -out /etc/nginx/exp.crt
fi

# 400 位觀眾、每人一條長連線，預設的 768 不夠
sed -i -E 's/worker_connections [0-9]+;/worker_connections 16384;/' /etc/nginx/nginx.conf
grep -q worker_rlimit_nofile /etc/nginx/nginx.conf ||
  sed -i '/^worker_processes/a worker_rlimit_nofile 65535;' /etc/nginx/nginx.conf
rm -f /etc/nginx/sites-enabled/default

sed -e "s/__BUCKET__/$BUCKET/g" -e "s/__S3_HOST__/$S3_HOST/g" -e "s/__CACHE_SIZE__/$CACHE_SIZE/g" \
  "$HERE/exp.conf" >/etc/nginx/conf.d/exp.conf
mkdir -p /var/cache/nginx/exp
chown -R www-data:www-data /var/cache/nginx

install -m 755 "$HERE/set-cache.sh" /usr/local/bin/exp-set-cache
install -m 755 "$HERE/bwlimit.sh" /usr/local/bin/exp-bwlimit
install -m 755 "$HERE/netmon.py" /usr/local/bin/exp-netmon
cat >/etc/systemd/system/exp-netmon.service <<'EOF'
[Unit]
Description=Record NIC throughput every second for CloudTube experiments
After=network-online.target

[Service]
ExecStart=/usr/bin/python3 /usr/local/bin/exp-netmon /var/log/exp-netmon.csv
Restart=always

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable --now exp-netmon
nginx -t
systemctl enable nginx
systemctl restart nginx
echo "nginx 快取已就緒：S3=$S3_HOST max_size=$CACHE_SIZE"

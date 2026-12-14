#!/usr/bin/env bash
# 把一台 Ubuntu 24.04 EC2（us-west-2，和 nginx 同一個可用區）裝成壓測機。以 root 執行：
#   sudo bash install.sh
# 會裝 ffmpeg（第一台壓測機也負責產生測試影片）、uv，並在 repo 裡安裝 experiments 需要的套件。
# 可以整段放進 EC2 user-data，見 experiments/README.md。
set -euxo pipefail
REPO=$(cd "$(dirname "$0")/../.." && pwd)
OWNER=${SUDO_USER:-ubuntu}

export DEBIAN_FRONTEND=noninteractive
apt-get -o DPkg::Lock::Timeout=600 update
apt-get -o DPkg::Lock::Timeout=600 install -y ffmpeg git curl
# 關掉自動更新，免得實驗跑到一半在背景裝套件、重啟服務（見 nginx/install.sh）
systemctl disable --now unattended-upgrades apt-daily.timer apt-daily-upgrade.timer || true

# 每位觀眾一條連線，400 人分三台時每台也要上百條；預設 1024 個檔案描述子留一點餘裕
cat >/etc/security/limits.d/90-locust.conf <<'EOF'
* soft nofile 65535
* hard nofile 65535
EOF

chown -R "$OWNER:$OWNER" "$REPO"
sudo -u "$OWNER" -H bash -lc "
  set -e
  command -v uv >/dev/null || curl -LsSf https://astral.sh/uv/install.sh | sh
  cd '$REPO'
  ~/.local/bin/uv sync --frozen --no-default-groups --group experiments
"
echo "壓測機已就緒：cd $REPO && uv run locust --version"

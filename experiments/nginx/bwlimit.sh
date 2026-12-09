#!/usr/bin/env bash
# 限制這台 nginx 送出的總頻寬，模擬頻寬有限的快取節點（實驗二每台 300 Mbps）。
#   sudo exp-bwlimit 300mbit   # 設定上限
#   sudo exp-bwlimit off       # 取消
#   exp-bwlimit status         # 查看目前設定
# 用 tc 的 token bucket filter 限制網卡的送出方向（nginx 給觀眾的影片都是送出流量）。
set -euo pipefail
IF=$(ip route get 8.8.8.8 | awk '{for (i = 1; i < NF; i++) if ($i == "dev") { print $(i + 1); exit }}')

case "${1:?用法：exp-bwlimit RATE | off | status}" in
  off) tc qdisc del dev "$IF" root 2>/dev/null || true; echo "$IF 已取消頻寬限制" ;;
  status) tc -s qdisc show dev "$IF" ;;
  *) tc qdisc replace dev "$IF" root tbf rate "$1" burst 1mb latency 50ms
     echo "$IF 送出頻寬上限 $1" ;;
esac

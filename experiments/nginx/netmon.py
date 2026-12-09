"""每秒記錄一次網卡流量，寫成 CSV：unix 時間、送出 Mbps、接收 Mbps。

在 nginx 機器上以 systemd 服務 exp-netmon 持續執行（install.sh 會裝好）。
分析時依每輪實驗的開始、結束時間切出那一段，用來確認 nginx 有沒有塞車。
只用標準函式庫，Ubuntu 內建的 python3 就能跑。
"""

import sys
import time
from pathlib import Path


def default_interface() -> str:
    # /proc/net/route 第一個目的地為 0.0.0.0 的介面就是預設路由
    for line in Path("/proc/net/route").read_text().splitlines()[1:]:
        fields = line.split()
        if fields[1] == "00000000":
            return fields[0]
    raise RuntimeError("找不到預設路由的網卡")


def read_bytes(interface: str) -> tuple[int, int]:
    stats = Path("/sys/class/net") / interface / "statistics"
    return int((stats / "tx_bytes").read_text()), int((stats / "rx_bytes").read_text())


def main() -> None:
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "exp-netmon.csv")
    interface = default_interface()
    new_file = not out.exists()
    with out.open("a", buffering=1) as f:
        if new_file:
            f.write("ts,tx_mbps,rx_mbps\n")
        tx0, rx0 = read_bytes(interface)
        t0 = time.time()
        next_tick = t0 + 1
        while True:
            time.sleep(max(0.0, next_tick - time.time()))
            tx, rx = read_bytes(interface)
            t = time.time()
            dt = t - t0
            f.write(f"{t:.3f},{(tx - tx0) * 8 / dt / 1e6:.2f},{(rx - rx0) * 8 / dt / 1e6:.2f}\n")
            tx0, rx0, t0 = tx, rx, t
            next_tick += 1


if __name__ == "__main__":
    main()

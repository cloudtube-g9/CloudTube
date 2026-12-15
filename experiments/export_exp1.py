"""把實驗一的原始紀錄轉成 worker/docs/design.md 第 10.1 節約定的格式，交給 C 畫圖。

uv run python experiments/export_exp1.py            # 讀 results/raw/exp1_d5_*
輸出到 results/exp1/（進 git，C 直接取用）：
  exp1_requests.csv   每個片段請求一列
  exp1_bandwidth.csv  nginx 每 10 秒的平均送出頻寬
  exp1_runs.csv       每輪的起訖時間與 nginx 使用時數
"""

import argparse
from pathlib import Path

import pandas as pd

RESULTS = Path(__file__).parent / "results"
RAW = RESULTS / "raw"
# 原始紀錄的組名 → (run_id, group, cache_mb)，順序就是實際執行順序
GROUPS = {
    "s3": ("r01", "s3", 0),
    "nginx50": ("r02", "nginx", 112.5),
    "nginx100": ("r03", "nginx", 225),
    "nginx200": ("r04", "nginx", 450),
}


def convert_requests(raw: pd.DataFrame, run_id: str, group: str, cache_mb: float) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "run_id": run_id,
            "group": group,
            "cache_mb": cache_mb,
            "user_id": raw["user"],
            "ts_start": raw["ts"],
            "video_id": raw["video"].map("v{:02d}".format),
            "seg_idx": raw["seg"],
            "latency_ms": raw["dl_ms"],
            "bytes": raw["bytes"],
            "status": raw["status"],
            "cache_result": "NA" if group == "s3" else raw["cache"],
        }
    ).sort_values("ts_start")


def average_bandwidth(netmon: pd.DataFrame, start: float, end: float) -> pd.DataFrame:
    """每秒的 tx_mbps 換成每 10 秒平均，ts 是該 10 秒的開頭。"""
    window = netmon[(netmon["ts"] >= start) & (netmon["ts"] < end)]
    bucket = start + (window["ts"] - start) // 10 * 10
    mean = window.groupby(bucket)["tx_mbps"].mean().round(2)
    return mean.rename("mbps").rename_axis("ts").reset_index()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--tag", default="exp1_d5")
    tag = parser.parse_args().tag

    events = pd.read_csv(RAW / f"{tag}_runs.csv", names=["run", "event", "ts"])
    times = events.pivot(index="run", columns="event", values="ts")
    netmon = pd.read_csv(RAW / f"{tag}_netmon.csv")

    requests, bandwidth, runs = [], [], []
    for name, (run_id, group, cache_mb) in GROUPS.items():
        files = sorted(RAW.glob(f"{tag}_{name}_ip-*.csv"))
        if not files:
            raise SystemExit(f"找不到 {tag}_{name} 的紀錄")
        raw = pd.concat(map(pd.read_csv, files))
        requests.append(convert_requests(raw, run_id, group, cache_mb))
        start, end = times.loc[f"{tag}_{name}", ["start", "end"]]
        nginx_hours = 0.0
        if group == "nginx":
            bandwidth.append(average_bandwidth(netmon, start, end).assign(run_id=run_id))
            nginx_hours = round((end - start) / 3600, 4)
        runs.append((run_id, group, cache_mb, start, end, nginx_hours))

    out = RESULTS / "exp1"
    out.mkdir(exist_ok=True)
    columns = ["run_id", "group", "cache_mb", "ts_start", "ts_end", "nginx_hours"]
    for name, table in {
        "requests": pd.concat(requests),
        "bandwidth": pd.concat(bandwidth),
        "runs": pd.DataFrame(runs, columns=columns),
    }.items():
        table.to_csv(out / f"exp1_{name}.csv", index=False, lineterminator="\n")
        print(f"{out / f'exp1_{name}.csv'}：{len(table)} 列")


if __name__ == "__main__":
    main()

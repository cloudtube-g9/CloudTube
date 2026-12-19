"""實驗二的彙整、成本與圖表。

uv run python experiments/analyze_exp2.py
讀 results/raw/exp2_*，輸出到 results/exp2/：summary.csv、cost.csv、fig*.png。
平穩期取每輪最後 5 分鐘（和實驗一相同）。
"""

import os
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd

RESULTS = Path(__file__).parent / "results"
RAW = Path(os.environ.get("EXP_RAW", RESULTS / "raw"))
OUT = RESULTS / "exp2"
TAG = "exp2"

USERS = [50, 100, 200, 300, 400]
# (分法, 快取台數)。1 台時兩種分法相同，只跑一次
SETUPS = [("none", 0), ("video", 1), ("random", 2), ("video", 2), ("random", 3), ("video", 3)]
STEADY_SECONDS = 300
CAP_MBPS = 300

# AWS 官方價目檔（2026-12-16 查詢，Linux 隨需、第一級距）
PRICE_EC2_HOUR = 0.085  # c5.large，us-west-2
PRICE_GET = 0.0004 / 1000  # S3 Standard GET，us-east-1
PRICE_INTERNET_GB = 0.09  # 傳出到網際網路，us-east-1 與 us-west-2 相同
PRICE_CROSS_REGION_GB = 0.02  # us-east-1 → us-west-2
GB = 2**30

BLUE, ORANGE, AQUA, YELLOW, VIOLET = "#257de0", "#f47230", "#00b894", "#f2a600", "#6a4ce2"
MODE_STYLE = {
    "none": ("Direct S3", BLUE),
    "random": ("Even routing", ORANGE),
    "video": ("Video-based routing", AQUA),
}
INK, INK_2, GRID = "#191919", "#666666", "#e4e4e4"


def steady(requests: pd.DataFrame) -> pd.DataFrame:
    return requests[requests["ts"] >= requests["ts"].max() - STEADY_SECONDS]


def summarize(requests: pd.DataFrame) -> dict:
    """一輪平穩期的指標。requests 是平穩期的逐段紀錄。"""
    ok = requests[(requests["status"] == 200) & requests["error"].isna()]
    cached = ok[ok["cache"].isin(["HIT", "MISS"])]
    hits = cached[cached["cache"] == "HIT"]
    misses = cached[cached["cache"] == "MISS"]
    direct = ok[ok["cache"] == "-"]
    pct = lambda part, whole: round(100 * len(part) / len(whole), 1) if len(whole) else None  # noqa: E731
    mean = lambda rows: round(rows["dl_ms"].mean(), 1) if len(rows) else None  # noqa: E731
    return {
        "requests": len(requests),
        "errors": len(requests) - len(ok),
        "mean_ms": mean(ok),
        "p50_ms": round(ok["dl_ms"].quantile(0.5), 1),
        "p95_ms": round(ok["dl_ms"].quantile(0.95), 1),
        "hit_pct": pct(hits, cached),
        "routed_to_s3_pct": pct(direct, ok),
        # 直接讀 S3 的，加上快取未命中、由 nginx 去 S3 拿的
        "served_by_s3_pct": round(100 * (len(direct) + len(misses)) / len(ok), 1),
        "hit_mean_ms": mean(hits),
        "miss_mean_ms": mean(misses),
        "direct_mean_ms": mean(direct),
        "over_6s": int((ok["dl_ms"] > 6000).sum()),
        "sent_gb": ok["bytes"].sum() / GB,
        "direct_gb": direct["bytes"].sum() / GB,
        "miss_gb": misses["bytes"].sum() / GB,
        "s3_gets": len(direct) + len(misses),
    }


def hourly_cost(run: dict, caches: int, seconds: float = STEADY_SECONDS) -> dict:
    """把平穩期換算成每小時成本（美元）。

    internet：觀眾在網際網路上（真實上線）。不論從 S3 或 nginx 送出，傳出單價相同。
    same_region：觀眾和快取同一區（本實驗的環境）。直接讀 S3 要付跨區傳輸，讀快取免費。
    """
    scale = 3600 / seconds
    machine = caches * PRICE_EC2_HOUR
    gets = run["s3_gets"] * scale * PRICE_GET
    miss_transfer = run["miss_gb"] * scale * PRICE_CROSS_REGION_GB
    direct_transfer = run["direct_gb"] * scale * PRICE_CROSS_REGION_GB
    egress = run["sent_gb"] * scale * PRICE_INTERNET_GB
    return {
        "machine": machine,
        "s3_get": gets,
        "cross_region_miss": miss_transfer,
        "cross_region_direct": direct_transfer,
        "internet_egress": egress,
        "total_internet": machine + gets + miss_transfer + egress,
        "total_same_region": machine + gets + miss_transfer + direct_transfer,
    }


def load() -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    netmon = [pd.read_csv(RAW / f"{TAG}_netmon_nginx{i}.csv") for i in range(3)]
    rows, costs, nodes = [], [], []
    for users in USERS:
        for mode, caches in SETUPS:
            name = f"{TAG}_u{users}_{mode}_c{caches}"
            files = sorted(RAW.glob(f"{name}_ip-*.csv"))
            if len(files) != 3:
                raise SystemExit(f"{name} 應該有 3 台壓測機的紀錄，找到 {len(files)} 份")
            window = steady(pd.concat(map(pd.read_csv, files)))
            run = summarize(window)
            key = {"users": users, "mode": mode, "caches": caches}

            # 每台快取各自的流量和命中時間：用私有 IP 對應到 nginx0〜2
            start, end = window["ts"].min(), window["ts"].max()
            ips = os.environ.get("NGINX_IPS", "172.31.24.72 172.31.17.224 172.31.17.78").split()
            loads = []
            for i in range(caches):
                sample = netmon[i][netmon[i]["ts"].between(start, end)]
                mbps = sample["tx_mbps"].mean()
                loads.append(mbps)
                hit = window[window["target"].str.endswith(ips[i]) & (window["cache"] == "HIT")]
                nodes.append({**key, "node": i, "mbps": mbps, "hit_ms": hit["dl_ms"].mean()})
            run["nginx_mbps"] = round(sum(loads) / caches, 1) if caches else None

            cost = hourly_cost(run, caches)
            views = run["requests"] / 10 * 3600 / STEADY_SECONDS
            cost["internet_per_1000_views"] = cost["total_internet"] / views * 1000
            cost["same_region_per_1000_views"] = cost["total_same_region"] / views * 1000
            rows.append({**key, **run})
            costs.append({**key, **{k: round(v, 4) for k, v in cost.items()}})
    return pd.DataFrame(rows), pd.DataFrame(costs), pd.DataFrame(nodes)


# ---------- 圖表 ----------


def style() -> None:
    plt.rcParams.update(
        {
            "font.family": ["Segoe UI", "DejaVu Sans"],
            "font.size": 13,
            "axes.edgecolor": GRID,
            "axes.labelcolor": INK_2,
            "axes.spines.top": False,
            "axes.spines.right": False,
            "axes.spines.left": False,
            "axes.grid": True,
            "axes.grid.axis": "y",
            "axes.axisbelow": True,
            "grid.color": GRID,
            "xtick.color": INK_2,
            "ytick.color": INK_2,
            "text.color": INK,
            "lines.linewidth": 2,
            "lines.markersize": 9,
            "lines.markeredgewidth": 2,
            "lines.markeredgecolor": "white",
            "savefig.dpi": 160,
        }
    )


def finish(fig, title: str, subtitle: str, filename: str, top: float = 0.78, **adjust) -> None:
    fig.text(0.04, 0.95, title, fontsize=20, fontweight="bold", va="top")
    fig.text(0.04, 0.875, subtitle, fontsize=13, color=INK_2, va="top")
    margins = {"left": 0.07, "right": 0.97, "bottom": 0.13, "wspace": 0.12}
    fig.subplots_adjust(top=top, **{**margins, **adjust})
    fig.savefig(OUT / filename)
    plt.close(fig)


def pick(summary: pd.DataFrame, mode: str, caches: int) -> pd.DataFrame:
    chosen = summary[(summary["mode"] == mode) & (summary["caches"] == caches)]
    return chosen.sort_values("users")


def plot_latency(summary, metric: str, title: str, subtitle: str, filename: str) -> None:
    fig, axes = plt.subplots(1, 3, figsize=(13, 6.2), sharey=True)
    for ax, caches in zip(axes, (1, 2, 3), strict=True):
        modes = ["none", "video"] if caches == 1 else ["none", "random", "video"]
        for mode in modes:
            label, color = MODE_STYLE[mode]
            data = pick(summary, mode, 0 if mode == "none" else caches)
            ax.plot(data["users"], data[metric], marker="o", color=color, label=label)
        ax.set_title(
            "1 cache (same for both routings)" if caches == 1 else f"{caches} caches", fontsize=14
        )
        ax.set_xticks(USERS)
        ax.set_xlabel("Viewers")
    axes[0].set_ylim(0, summary[metric].max() * 1.08)
    axes[0].set_ylabel("Segment download time (ms)")
    handles, labels = axes[1].get_legend_handles_labels()
    fig.legend(handles, labels, loc="lower center", ncol=3, frameon=False)
    finish(fig, title, subtitle, filename, bottom=0.2)


def plot_hit_rate(summary) -> None:
    fig, axes = plt.subplots(1, 5, figsize=(13, 6), sharey=True)
    for ax, users in zip(axes, USERS, strict=True):
        one = pick(summary, "video", 1).set_index("users").loc[users, "hit_pct"]
        for mode in ("random", "video"):
            label, color = MODE_STYLE[mode]
            rates = [one] + [
                pick(summary, mode, n).set_index("users").loc[users, "hit_pct"] for n in (2, 3)
            ]
            ax.plot([1, 2, 3], rates, marker="o", color=color, label=label)
            offset = 12 if mode == "video" else -22
            ax.annotate(
                f"{rates[-1]:.0f}%",
                (3, rates[-1]),
                (0, offset),
                textcoords="offset points",
                ha="center",
            )
        ax.set_title(f"{users} viewers", fontsize=14)
        ax.set_xticks([1, 2, 3])
        ax.set_xlim(0.7, 3.4)
        ax.set_ylim(0, 100)
        ax.set_xlabel("Caches")
    axes[0].set_ylabel("Cache hit rate (%)")
    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="lower center", ncol=2, frameon=False)
    finish(
        fig,
        "More caches raise the hit rate only with video-based routing",
        "Even routing repeats popular videos on every cache; video-based routing does not",
        "fig2_hit_rate.png",
        bottom=0.2,
    )


def plot_s3_share(summary) -> None:
    fig, axes = plt.subplots(1, 2, figsize=(13, 6), sharey=True)
    blues = {1: "#84b9f3", 2: "#257de0", 3: "#0e3d7e"}
    panels = [
        ("routed_to_s3_pct", "Requests routed to S3"),
        ("served_by_s3_pct", "Requests served by S3 (including cache misses)"),
    ]
    for ax, (metric, title) in zip(axes, panels, strict=True):
        for caches, color in blues.items():
            data = pick(summary, "video", caches)
            ax.plot(
                data["users"],
                data[metric],
                marker="o",
                color=color,
                label=f"{caches} cache" + ("s" if caches > 1 else ""),
                clip_on=False,
                zorder=3,
            )
            last = data.iloc[-1]
            ax.annotate(
                f"{last[metric]:.0f}%",
                (last["users"], last[metric]),
                (10, -5),
                textcoords="offset points",
            )
        ax.set_title(title, fontsize=14)
        ax.set_xticks(USERS)
        ax.set_xlim(35, 430)
        ax.set_ylim(0, 100)
        ax.set_xlabel("Viewers")
    axes[0].set_ylabel("Share of all requests (%)")
    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="lower center", ncol=3, frameon=False)
    finish(
        fig,
        "Viewers beyond the cache limit are sent to S3",
        "Video-based routing, limit of 96 viewers per cache. Without caches, both are 100%",
        "fig3_s3_share.png",
        bottom=0.2,
    )


def plot_saturation(nodes, direct_ms: float) -> None:
    fig, ax = plt.subplots(figsize=(13, 6))
    ax.scatter(nodes["mbps"], nodes["hit_ms"], s=90, color=BLUE, edgecolor="white", linewidth=1.5)
    ax.axvline(CAP_MBPS, color=INK_2, lw=1.5, ls=(0, (6, 4)))
    ax.text(CAP_MBPS - 4, 1200, f"{CAP_MBPS} Mbps cap", ha="right", color=INK_2)
    ax.axhline(direct_ms, color=INK_2, lw=1.5, ls=(0, (6, 4)))
    ax.text(2, direct_ms + 18, f"Direct S3 mean at 400 viewers: {direct_ms:.0f} ms", color=INK_2)
    ax.set_xlim(0, 315)
    ax.set_ylim(0, 1300)
    ax.set_xlabel("Average traffic sent by the cache (Mbps)")
    ax.set_ylabel("Mean download time of cache hits (ms)")
    finish(
        fig,
        "Cache hits also slow down when bandwidth is nearly full",
        "Each dot is one cache in one run; cache hits only",
        "fig4_saturation.png",
    )


def plot_cost(cost) -> None:
    data = cost[cost["users"] == 400]
    labels = ["No\ncache", "1\ncache"]
    labels += [f"{n} caches\n{mode}" for n in (2, 3) for mode in ("even", "by video")]
    parts = [
        ("Cross-region transfer (S3 → us-west-2)", YELLOW),
        ("Cache instances", VIOLET),
        ("S3 requests", BLUE),
    ]
    miss, direct = data["cross_region_miss"], data["cross_region_direct"]
    machine, gets = data["machine"], data["s3_get"]
    egress = data["internet_egress"].mean()
    panels = [
        (
            f"Viewers on the internet\n(plus about ${egress:.0f}/hour of data out in every setup)",
            [miss, machine, gets],
        ),
        (
            "Viewers in the same region as the caches\n(our test environment)",
            [miss + direct, machine, gets],
        ),
    ]
    fig, axes = plt.subplots(1, 2, figsize=(13, 6.6), sharey=True)
    for ax, (title, values) in zip(axes, panels, strict=True):
        bottom = [0.0] * len(data)
        for (label, color), value in zip(parts, values, strict=True):
            ax.bar(
                range(len(data)),
                value,
                bottom=bottom,
                width=0.42,
                color=color,
                label=label,
                edgecolor="white",
                linewidth=0.5,
            )
            bottom = [b + v for b, v in zip(bottom, value, strict=True)]
        for x, total in enumerate(bottom):
            ax.annotate(
                f"${total:.2f}", (x, total), (0, 5), textcoords="offset points", ha="center"
            )
        ax.set_title(title, fontsize=14)
        ax.set_xticks(range(len(data)), labels, fontsize=12)
    axes[0].set_ylim(0, 13)
    axes[0].set_ylabel("Cost per hour (USD)")
    handles, names = axes[0].get_legend_handles_labels()
    fig.legend(handles, names, loc="lower center", ncol=3, frameon=False)
    finish(
        fig,
        "Whether caches save money depends on where viewers are",
        "Hourly cost at 400 viewers, from the steady state; shared costs are excluded",
        "fig5_cost.png",
        top=0.73,
        bottom=0.19,
    )


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    summary, cost, nodes = load()
    drop = ["sent_gb", "direct_gb", "miss_gb", "s3_gets"]
    summary.drop(columns=drop).to_csv(OUT / "summary.csv", index=False)
    cost.to_csv(OUT / "cost.csv", index=False)

    style()
    note = "steady state (last 5 minutes of each run)"
    plot_latency(
        summary,
        "p50_ms",
        "Video-based routing can beat S3 with few viewers; S3 wins under load",
        f"Median download time, {note}",
        "fig1_median_latency.png",
    )
    plot_latency(
        summary,
        "p95_ms",
        "The slowest 5% differ more, but all stay well below the 6 s segment length",
        f"95th percentile download time, {note}",
        "fig1b_p95_latency.png",
    )
    plot_hit_rate(summary)
    plot_s3_share(summary)
    plot_saturation(nodes, pick(summary, "none", 0)["mean_ms"].iloc[-1])
    plot_cost(cost)
    print(summary.drop(columns=drop).to_string(index=False))
    print(cost.to_string(index=False))


if __name__ == "__main__":
    main()

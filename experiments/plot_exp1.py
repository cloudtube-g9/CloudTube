"""實驗一的圖表（q1〜q3），中文版與英文版。

uv run python experiments/plot_exp1.py
讀 results/exp1/exp1_requests.csv，輸出到 results/exp1/中文圖表、英文圖表。
速度以中位數和 p95 比較（和實驗二相同）。平穩期取每輪最後 5 分鐘。
費用圖 q4 不由這支程式產生。
"""

from math import floor
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd
from matplotlib.lines import Line2D
from matplotlib.patches import Patch

OUT = Path(__file__).parent / "results" / "exp1"
RUNS = ["r01", "r02", "r03", "r04"]  # S3、nginx 112.5 / 225 / 450 MB
COLORS = ["#257de0", "#f47230", "#00b894", "#d18f00"]
SIZES = ["112.5 MB", "225 MB", "450 MB"]
P95_COLOR, INK, INK_2, GRID = "#aebbd0", "#191919", "#555555", "#e4e4e4"
STEADY_SECONDS = 300
BIN_SECONDS = 20

ZH = {
    "folder": "中文圖表",
    "files": ["q1_快取比S3快多少.png", "q2_快取怎麼變快.png", "q3_容量有多重要.png"],
    "font": ["Microsoft JhengHei"],
    "s3": "直接讀 S3",
    "median": "中位數",
    "mean": "平均",
    "hit": "命中",
    "miss": "未命中",
    "q1": "快取比 S3 快多少",
    "steady_time": "平穩後的下載時間",
    "hit_miss": "命中 vs 未命中（中位數）",
    "time": "下載時間（ms）",
    "median_ms": "中位數（ms）",
    "q2": "快取怎麼變快",
    "median_bins": "下載時間中位數（每 20 秒）",
    "hit_bins": "命中率（每 20 秒）",
    "elapsed": "經過時間（分鐘）",
    "ramp": "進場中",
    "hit_rate": "命中率（%）",
    "q3": "容量有多重要",
    "steady_hit": "平穩後命中率",
    "size": "nginx 快取容量",
}
EN = {
    "folder": "英文圖表",
    "files": ["q1_cache_vs_s3_speed.png", "q2_cache_warm_up.png", "q3_cache_size.png"],
    "font": ["Segoe UI", "DejaVu Sans"],
    "s3": "S3 direct",
    "median": "Median",
    "mean": "Mean",
    "hit": "Hit",
    "miss": "Miss",
    "q1": "How much faster is the cache than S3?",
    "steady_time": "Steady-state download time",
    "hit_miss": "Hit vs. miss (median)",
    "time": "Download time (ms)",
    "median_ms": "Median (ms)",
    "q2": "How the cache warms up",
    "median_bins": "Median download time (20 s bins)",
    "hit_bins": "Hit rate (20 s bins)",
    "elapsed": "Elapsed time (min)",
    "ramp": "Ramp-up",
    "hit_rate": "Hit rate (%)",
    "q3": "How much does cache size matter?",
    "steady_hit": "Steady-state hit rate",
    "size": "nginx cache size",
}


def whole(value: float) -> int:
    """四捨五入（round 遇到 .5 會取偶數）。"""
    return floor(value + 0.5)


def steady(requests: pd.DataFrame) -> pd.DataFrame:
    return requests[requests["ts_start"] >= requests["ts_start"].max() - STEADY_SECONDS]


def hit_pct(requests: pd.DataFrame) -> float:
    return 100 * (requests["cache_result"] == "HIT").mean()


def style(font: list[str]) -> None:
    plt.rcParams.update(
        {
            "font.family": font,
            "font.size": 15,
            "axes.edgecolor": "#bbbbbb",
            "axes.labelcolor": INK_2,
            "axes.spines.top": False,
            "axes.spines.right": False,
            "axes.titlelocation": "left",
            "axes.titlesize": 16,
            "axes.grid": True,
            "axes.axisbelow": True,
            "grid.color": GRID,
            "xtick.color": INK_2,
            "ytick.color": INK_2,
            "text.color": INK,
            "savefig.dpi": 180,
        }
    )


def save(fig, text: dict, number: int) -> None:
    title = text[f"q{number}"]
    fig.text(0.02, 0.965, title, fontsize=21, fontweight="bold", va="top")
    fig.savefig(OUT / text["folder"] / text["files"][number - 1])
    plt.close(fig)


def label(ax, x: float, value: float, text: str, **kwargs) -> None:
    ax.annotate(text, (x, value), (0, 4), textcoords="offset points", ha="center", **kwargs)


def plot_speed(stable: dict, text: dict) -> None:
    fig, (left, right) = plt.subplots(
        1, 2, figsize=(15, 6), gridspec_kw={"width_ratios": [1.35, 1]}
    )
    for row, (run, color) in enumerate(zip(RUNS, COLORS, strict=True)):
        times = stable[run]["latency_ms"]
        median, mean, p95 = times.median(), times.mean(), times.quantile(0.95)
        y = 3 - row
        left.plot([min(median, mean), p95], [y, y], color="#cfcfcf", lw=8, zorder=1)
        left.plot([p95, p95], [y - 0.2, y + 0.2], color=color, lw=4, zorder=2)
        left.scatter(mean, y, s=120, color=color, edgecolor="white", zorder=3)
        left.scatter(median, y, s=120, color="white", edgecolor=color, linewidth=3, zorder=4)
        values = [(text["median"], median), (text["mean"], mean), ("p95", p95)]
        note = "   ".join(f"{name} {whole(value)}" for name, value in values)
        left.text(p95 + 14, y, note, va="center", fontsize=13)
    left.set_yticks(range(4), [f"nginx {size}" for size in SIZES[::-1]] + [text["s3"]])
    left.set_xlim(0, 980)
    left.set_ylim(-0.5, 3.5)
    left.grid(axis="y", visible=False)
    left.set_xlabel(text["time"])
    left.set_title(text["steady_time"], pad=40)
    marks = [
        Line2D([], [], marker="o", ls="", mfc="white", mec="#666", mew=2.5, ms=10),
        Line2D([], [], marker="o", ls="", color="#666", ms=10),
        Line2D([], [], marker="|", ls="", color="#666", mew=3.5, ms=16),
    ]
    legend = {"frameon": False, "loc": "lower right", "bbox_to_anchor": (1, 0.98), "fontsize": 13}
    left.legend(marks, [text["median"], text["mean"], "p95"], ncol=3, **legend)

    for i, (run, color) in enumerate(zip(RUNS[1:], COLORS[1:], strict=True)):
        for x, result, alpha in ((i - 0.19, "HIT", 0.45), (i + 0.19, "MISS", 1)):
            rows = stable[run][stable[run]["cache_result"] == result]
            median = rows["latency_ms"].median()
            right.bar(x, median, width=0.36, color=color, alpha=alpha)
            label(right, x, median, str(whole(median)), fontsize=14)
    direct = stable["r01"]["latency_ms"].median()
    right.axhline(direct, color=COLORS[0], ls="--", lw=2)
    right.set_xticks(range(3), SIZES)
    right.set_ylim(0, 185)
    right.grid(axis="x", visible=False)
    right.set_xlabel(text["size"])
    right.set_ylabel(text["median_ms"])
    right.set_title(text["hit_miss"], pad=40)
    marks = [
        Patch(color="#888", alpha=0.45),
        Patch(color="#888"),
        Line2D([], [], color=COLORS[0], ls="--", lw=2),
    ]
    names = [text["hit"], text["miss"], f"{text['s3']} {whole(direct)}"]
    right.legend(marks, names, ncol=3, columnspacing=1.2, **legend)
    fig.subplots_adjust(left=0.125, right=0.985, top=0.77, bottom=0.13, wspace=0.17)
    save(fig, text, 1)


def plot_warm_up(requests: pd.DataFrame, text: dict) -> None:
    fig, (left, right) = plt.subplots(1, 2, figsize=(15, 6.2))
    for run, color in zip(RUNS, COLORS, strict=True):
        rows = requests[requests["run_id"] == run]
        bins = (rows["ts_start"] - rows["ts_start"].min()) // BIN_SECONDS
        groups = rows.groupby(bins)
        minutes = [(b + 0.5) * BIN_SECONDS / 60 for b in groups.groups]
        left.plot(minutes, groups["latency_ms"].median(), color=color, lw=2.5)
        if run != "r01":
            rates = [hit_pct(group) for _, group in groups]
            right.plot(minutes, rates, color=color, lw=2.5)
    panels = [(left, "median_bins", "time"), (right, "hit_bins", "hit_rate")]
    for ax, title, ylabel in panels:
        ax.axvspan(0, 1, color="#000000", alpha=0.05, lw=0)
        ax.text(1.1, 0.97, text["ramp"], transform=ax.get_xaxis_transform(), fontsize=12)
        ax.texts[-1].set(ha="left", va="top", color=INK_2)
        ax.set_xlim(0, 10.35)
        ax.set_xticks(range(11))
        ax.set_ylim(bottom=0)
        ax.set_xlabel(text["elapsed"])
        ax.set_ylabel(text[ylabel])
        ax.set_title(text[title])
    right.set_ylim(0, 100)
    lines = [Line2D([], [], color=color, lw=3) for color in COLORS]
    names = [text["s3"]] + [f"nginx {size}" for size in SIZES]
    fig.legend(lines, names, loc="lower center", ncol=4, frameon=False)
    fig.subplots_adjust(left=0.07, right=0.985, top=0.84, bottom=0.2, wspace=0.17)
    save(fig, text, 2)


def plot_size(stable: dict, text: dict) -> None:
    fig, (left, right) = plt.subplots(
        1, 2, figsize=(15, 6.2), gridspec_kw={"width_ratios": [1, 1.4]}
    )
    for i, (run, color) in enumerate(zip(RUNS[1:], COLORS[1:], strict=True)):
        rate = hit_pct(stable[run])
        left.bar(i, rate, width=0.55, color=color)
        label(left, i, rate, f"{rate:.1f}%", fontweight="bold")
    left.set_xticks(range(3), SIZES)
    left.set_ylim(0, 75)
    left.set_xlabel(text["size"])
    left.set_ylabel(text["hit_rate"])
    left.set_title(text["steady_hit"])

    for shift, name, quantile, color in (
        (-0.18, text["median"], 0.5, COLORS[0]),
        (0.18, "p95", 0.95, P95_COLOR),
    ):
        values = [stable[run]["latency_ms"].quantile(quantile) for run in RUNS]
        right.bar([i + shift for i in range(4)], values, width=0.34, color=color, label=name)
        for i, value in enumerate(values):
            weight = "bold" if quantile == 0.5 else "normal"
            label(right, i + shift, value, str(whole(value)), fontweight=weight)
    right.set_xticks(range(4), [text["s3"], *SIZES])
    right.set_ylim(0, 660)
    right.set_xlabel(text["size"])
    right.set_ylabel(text["time"])
    right.set_title(text["steady_time"])
    right.legend(frameon=False, loc="upper left")
    for ax in (left, right):
        ax.grid(axis="x", visible=False)
    fig.subplots_adjust(left=0.07, right=0.985, top=0.83, bottom=0.14, wspace=0.17)
    save(fig, text, 3)


def main() -> None:
    requests = pd.read_csv(OUT / "exp1_requests.csv", keep_default_na=False)
    stable = {run: steady(rows) for run, rows in requests.groupby("run_id")}
    for text in (ZH, EN):
        style(text["font"])
        plot_speed(stable, text)
        plot_warm_up(requests, text)
        plot_size(stable, text)


if __name__ == "__main__":
    main()

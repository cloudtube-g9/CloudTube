import pandas as pd
import pytest
from analyze_exp2 import GB, hourly_cost, steady, summarize


def rows(*items):
    columns = ["ts", "status", "bytes", "dl_ms", "cache", "error"]
    return pd.DataFrame(items, columns=columns)


def test_steady_keeps_last_five_minutes():
    data = rows(*[(t, 200, 1, 1.0, "HIT", None) for t in (0, 299, 300, 600)])
    assert list(steady(data)["ts"]) == [300, 600]


def test_summarize_counts_misses_as_served_by_s3():
    data = rows(
        (0, 200, 10, 10.0, "HIT", None),
        (1, 200, 10, 10.0, "HIT", None),
        (2, 200, 10, 100.0, "MISS", None),
        (3, 200, 10, 120.0, "-", None),
        (4, 503, 0, 5.0, "-", "code=503"),
    )
    result = summarize(data)
    assert result["errors"] == 1
    assert result["hit_pct"] == pytest.approx(66.7)  # 直接讀 S3 的不算進命中率
    assert result["routed_to_s3_pct"] == 25.0
    assert result["served_by_s3_pct"] == 50.0
    assert result["mean_ms"] == 60.0  # 失敗的請求不算進下載時間


def test_hourly_cost():
    run = {"s3_gets": 1000, "miss_gb": 1.0, "direct_gb": 2.0, "sent_gb": 10.0}
    cost = hourly_cost(run, caches=2, seconds=3600)
    assert cost["total_internet"] == pytest.approx(0.17 + 0.0004 + 0.02 + 0.9)
    assert cost["total_same_region"] == pytest.approx(0.17 + 0.0004 + 0.02 + 0.04)
    assert GB == 2**30

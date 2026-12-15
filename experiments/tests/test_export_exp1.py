import pandas as pd
from export_exp1 import average_bandwidth, convert_requests


def test_convert_requests_uses_agreed_format():
    raw = pd.DataFrame(
        [(5.0, 17, 7, 3, 200, 2250112, 12.9, "HIT")],
        columns=["ts", "user", "video", "seg", "status", "bytes", "dl_ms", "cache"],
    )
    out = convert_requests(raw, "r03", "nginx", 225)
    assert ",".join(out.columns) == (
        "run_id,group,cache_mb,user_id,ts_start,video_id,seg_idx,latency_ms,bytes,status,cache_result"
    )
    assert out.iloc[0].tolist() == [
        "r03",
        "nginx",
        225,
        17,
        5.0,
        "v07",
        3,
        12.9,
        2250112,
        200,
        "HIT",
    ]
    assert convert_requests(raw, "r01", "s3", 0)["cache_result"].tolist() == ["NA"]


def test_average_bandwidth_groups_by_ten_seconds():
    netmon = pd.DataFrame({"ts": [99, 100, 109, 110, 120], "tx_mbps": [9, 1, 3, 5, 9]})
    out = average_bandwidth(netmon, 100, 120)
    assert out["ts"].tolist() == [100, 110]
    assert out["mbps"].tolist() == [2, 5]

from collections import Counter

import pytest
from router import Router, capacity_for, create_app

S3 = "https://s3"
CACHES = ["https://c0", "https://c1", "https://c2"]


class FakeClock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def make(mode, caches=3, capacity=100):
    clock = FakeClock()
    r = Router(CACHES, S3, capacity, view_seconds=60, clock=clock)
    r.configure(mode, caches, seed=1)
    return r, clock


def test_capacity_from_bandwidth():
    # 300 Mbps ÷ 3 Mbps = 100 人
    assert capacity_for(300e6, viewer_bps=3e6) == 100


def test_none_always_s3():
    r, _ = make("none")
    assert {r.route(v) for v in range(1, 51)} == {(S3, -1)}


def test_video_mode_is_sticky_and_spreads_by_rank():
    r, _ = make("video")
    assert r.route(1) == ("https://c0", 0)
    assert r.route(2) == ("https://c1", 1)
    assert r.route(3) == ("https://c2", 2)
    assert r.route(4) == ("https://c0", 0)
    assert r.route(1) == ("https://c0", 0)


def test_random_mode_uses_all_caches_evenly():
    r, _ = make("random", capacity=10_000)
    counts = Counter(r.route(1)[1] for _ in range(3000))
    assert set(counts) == {0, 1, 2}
    assert all(800 < n < 1200 for n in counts.values())


def test_full_cache_falls_back_to_s3_until_views_end():
    r, clock = make("video", caches=1, capacity=2)
    assert r.route(1)[1] == 0
    assert r.route(2)[1] == 0
    assert r.route(3) == (S3, -1)  # 滿了
    clock.t = 59.9
    assert r.route(4) == (S3, -1)
    clock.t = 60.0  # 前兩次觀看結束
    assert r.route(5)[1] == 0
    assert r.stats()["routed"] == {"s3": 2, "cache0": 3}


def test_configure_limits_cache_count_and_resets():
    r, _ = make("video", caches=2)
    assert {r.route(v)[1] for v in range(1, 10)} == {0, 1}
    r.configure("video", 1, seed=1)
    assert r.stats()["routed"] == {}
    with pytest.raises(ValueError):
        r.configure("video", 4, seed=1)
    with pytest.raises(ValueError):
        r.configure("round-robin", 1, seed=1)


def test_http_api():
    r, _ = make("none")
    client = create_app(r).test_client()
    assert client.post("/config", json={"mode": "video", "caches": 2}).status_code == 200
    assert client.get("/route?video=2").get_json() == {"target": "https://c1", "cache": 1}
    assert client.get("/route").status_code == 400
    assert client.post("/config", json={"mode": "x", "caches": 1}).status_code == 400
    assert client.get("/stats").get_json()["active"] == [0, 1]

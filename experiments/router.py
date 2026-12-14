"""實驗二的路由 API：觀眾按下播放時先問這裡，這次觀看要去哪一台快取，還是直接讀 S3。

三種分法（提案 5.3）：
  none   不用快取，全部讀 S3（基準）
  random 平均分：觀眾隨機分到任一台快取
  video  依影片分：同一部影片固定去同一台快取（第 v 部去第 (v-1) mod N 台）

分到的那台已經滿了（同時在看的人數達到上限），這次觀看改讀 S3。
一次觀看 60 秒（10 段），所以「同時在看的人數」= 過去 60 秒內分到這台的觀看數。
上限由每台的頻寬上限換算：300 Mbps ÷ 每位觀眾約 3.1 Mbps ≈ 96 人。

執行（壓測機上）：
  CACHES=https://172.31.1.1,https://172.31.1.2 S3_URL=https://BUCKET.s3.us-east-1.amazonaws.com \
    uv run flask --app experiments/router.py run --host 0.0.0.0 --port 8080

API：
  GET  /route?video=7   → {"target": "https://172.31.1.2", "cache": 1}；讀 S3 時 cache 為 -1
  POST /config          設定這一輪：{"mode": "video", "caches": 2, "seed": 42}，並清空計數
  GET  /stats           每台目前的人數、各去處累計次數
"""

import os
import random
import threading
import time
from collections import Counter, deque

from exp_common import SEGMENT_BYTES, SEGMENT_SECONDS, SEGMENTS_PER_VIEW
from flask import Flask, jsonify, request

MODES = ("none", "random", "video")
VIEW_SECONDS = SEGMENT_SECONDS * SEGMENTS_PER_VIEW
VIEWER_BPS = SEGMENT_BYTES * 8 / SEGMENT_SECONDS


def capacity_for(limit_bps: float, viewer_bps: float = VIEWER_BPS) -> int:
    """一台快取的頻寬上限可以同時服務幾位觀眾。"""
    return int(limit_bps // viewer_bps)


class Router:
    def __init__(self, caches: list[str], s3_url: str, capacity: int,
                 view_seconds: float = VIEW_SECONDS, clock=time.monotonic):  # fmt: skip
        self.all_caches = caches
        self.s3_url = s3_url
        self.capacity = capacity
        self.view_seconds = view_seconds
        self.clock = clock
        self.lock = threading.Lock()
        self.configure("none", len(caches), seed=42)

    def configure(self, mode: str, caches: int, seed: int) -> None:
        if mode not in MODES:
            raise ValueError(f"mode 要是 {MODES} 之一")
        if not 0 <= caches <= len(self.all_caches):
            raise ValueError(f"caches 要在 0〜{len(self.all_caches)} 之間")
        with self.lock:
            self.mode = mode
            self.caches = self.all_caches[:caches]
            self.rng = random.Random(seed)
            self.active = [deque() for _ in self.caches]  # 每台：各次觀看的結束時間
            self.counts = Counter()

    def _expire(self, now: float) -> None:
        for q in self.active:
            while q and q[0] <= now:
                q.popleft()

    def route(self, video: int) -> tuple[str, int]:
        """回傳（網址, 快取編號）；讀 S3 時編號為 -1。"""
        with self.lock:
            now = self.clock()
            self._expire(now)
            if self.mode == "none" or not self.caches:
                i = -1
            elif self.mode == "random":
                i = self.rng.randrange(len(self.caches))
            else:
                i = (video - 1) % len(self.caches)
            if i >= 0 and len(self.active[i]) >= self.capacity:
                i = -1  # 分到的那台滿了，改讀 S3
            if i >= 0:
                self.active[i].append(now + self.view_seconds)
            self.counts[i] += 1
            return (self.s3_url if i < 0 else self.caches[i]), i

    def stats(self) -> dict:
        with self.lock:
            self._expire(self.clock())
            return {
                "mode": self.mode,
                "caches": self.caches,
                "capacity": self.capacity,
                "active": [len(q) for q in self.active],
                "routed": {
                    ("s3" if k < 0 else f"cache{k}"): v for k, v in sorted(self.counts.items())
                },
            }


def create_app(router: Router) -> Flask:
    app = Flask(__name__)

    @app.get("/route")
    def route():
        video = request.args.get("video", type=int)
        if video is None or video < 1:
            return jsonify(error="video 要是正整數"), 400
        target, cache = router.route(video)
        return jsonify(target=target, cache=cache)

    @app.post("/config")
    def config():
        body = request.get_json(force=True)
        try:
            router.configure(body["mode"], int(body["caches"]), int(body.get("seed", 42)))
        except (KeyError, ValueError) as e:
            return jsonify(error=str(e)), 400
        return jsonify(router.stats())

    @app.get("/stats")
    def stats():
        return jsonify(router.stats())

    return app


def _from_env() -> Flask:
    caches = [c.strip() for c in os.environ.get("CACHES", "").split(",") if c.strip()]
    limit_bps = float(os.environ.get("LIMIT_MBPS", "300")) * 1e6
    capacity = int(os.environ.get("CAPACITY", capacity_for(limit_bps)))
    return create_app(Router(caches, os.environ["S3_URL"], capacity))


if os.environ.get("S3_URL"):
    app = _from_env()

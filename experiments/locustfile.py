"""實驗一、二的觀眾模擬（Locust）。

每位觀眾：
  1. 在 0〜6 秒內隨機時間開始。
  2. 依 Zipf（α = 0.8）選一部影片，從第 1 段開始看 10 段（60 秒）。
     像真的播放器一樣，第 i 段在開始看之後第 6×i 秒要（下載太慢就順延）。
  3. 看完立刻換下一部。

--host 決定觀眾向誰要片段：
  單純 S3：    --host https://BUCKET.s3.us-east-1.amazonaws.com
  S3 + 快取：  --host https://NGINX_IP

每一段寫一行到 CSV（experiments/results/raw/{EXP_RUN}_{主機名}_{pid}.csv）：
  ts       送出請求的 unix 時間
  run      EXP_RUN
  user     觀眾編號（同一個 EXP_SEED 下，同編號的觀眾點播順序永遠相同）
  video    影片編號 1〜50（1 最熱門）
  seg      段號 0〜9
  target   向誰要的（host）
  status   HTTP 狀態碼，連線失敗為 0
  bytes    收到的位元組數
  dl_ms    送出請求到該段下載完成的毫秒數
  cache    nginx 的 X-Cache-Status（HIT / MISS / ...），直接讀 S3 時為 "-"
  error    錯誤訊息，成功時為空

環境變數：EXP_RUN（這一輪的名字，預設 test）、EXP_SEED（預設 42）、EXP_OUT（輸出資料夾）。
"""

import csv
import itertools
import os
import socket
import time
from pathlib import Path

import gevent
from exp_common import (
    SEGMENT_SECONDS,
    SEGMENTS_PER_VIEW,
    START_JITTER_SECONDS,
    ZipfPicker,
    segment_key,
    user_rng,
)
from locust import FastHttpUser, constant, events, task
from locust.runners import MasterRunner, WorkerRunner

RUN = os.environ.get("EXP_RUN", "test")
SEED = int(os.environ.get("EXP_SEED", "42"))
OUT_DIR = Path(os.environ.get("EXP_OUT", Path(__file__).parent / "results" / "raw"))
FIELDS = [
    "ts", "run", "user", "video", "seg", "target", "status", "bytes", "dl_ms", "cache", "error",
]  # fmt: skip

PICKER = ZipfPicker()
_user_ids = itertools.count()
_log: dict = {}


@events.init.add_listener
def _open_log(environment, **_kwargs):
    if isinstance(environment.runner, MasterRunner):
        return  # 分散式執行時，master 不送請求，不用寫紀錄
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    path = OUT_DIR / f"{RUN}_{socket.gethostname()}_{os.getpid()}.csv"
    f = path.open("w", newline="", buffering=1024 * 1024)
    writer = csv.writer(f)
    writer.writerow(FIELDS)
    _log.update(file=f, writer=writer, path=path)


@events.test_stop.add_listener
def _flush_log(**_kwargs):
    if "file" in _log:
        _log["file"].flush()


@events.quitting.add_listener
def _close_log(**_kwargs):
    if "file" in _log:
        _log["file"].close()
        print(f"紀錄已寫到 {_log['path']}")


def _worker_index(environment) -> int:
    runner = environment.runner
    return runner.worker_index if isinstance(runner, WorkerRunner) else 0


class Viewer(FastHttpUser):
    wait_time = constant(0)
    # 每位觀眾自己的連線，第一次連上後一直沿用（提案 5.1「連線」）
    concurrency = 1

    def on_start(self):
        # 多台壓測機時，每台的觀眾編號錯開，避免兩台的觀眾點播順序一樣
        self.user_id = _worker_index(self.environment) * 100_000 + next(_user_ids)
        self.rng = user_rng(SEED, self.user_id)
        gevent.sleep(self.rng.uniform(0, START_JITTER_SECONDS))

    @task
    def watch(self):
        video = PICKER.pick(self.rng)
        started = time.monotonic()
        for seg in range(SEGMENTS_PER_VIEW):
            delay = started + seg * SEGMENT_SECONDS - time.monotonic()
            if delay > 0:
                gevent.sleep(delay)
            self.fetch(video, seg)

    def fetch(self, video: int, seg: int):
        ts = time.time()
        t0 = time.perf_counter()
        with self.client.get(
            "/" + segment_key(video, seg), name="segment", catch_response=True
        ) as resp:
            dl_ms = (time.perf_counter() - t0) * 1000
            body = resp.content or b""
            status = resp.status_code or 0
            cache = (resp.headers or {}).get("X-Cache-Status", "-")
            error = ""
            if status != 200 or not body:
                error = str(resp.error or f"HTTP {status}")[:200]
                resp.failure(error)
        if "writer" in _log:
            _log["writer"].writerow(
                [f"{ts:.3f}", RUN, self.user_id, video, seg, self.host, status, len(body),
                 f"{dl_ms:.1f}", cache, error]
            )  # fmt: skip

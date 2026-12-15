"""實驗一、二共用的設定與觀眾行為。

數值都照 docs/proposal.pdf 第 5 節：50 部影片、每段 6 秒、每次觀看 10 段（60 秒）、
Zipf α = 0.8 選片。開始時間依 docs/decisions.md D5 改為 0〜60 秒內隨機（提案是 0〜6 秒）。
"""

import bisect
import random
from itertools import accumulate

N_VIDEOS = 50
VIDEO_SECONDS = 300
SEGMENT_SECONDS = 6
SEGMENTS_PER_VIDEO = VIDEO_SECONDS // SEGMENT_SECONDS
SEGMENTS_PER_VIEW = 10
ZIPF_ALPHA = 0.8
# 一次觀看的長度：讓觀眾的段號錯開，不會全部同步換片（D5）
START_JITTER_SECONDS = 60.0
BITRATE_BPS = 3_000_000
SEGMENT_BYTES = BITRATE_BPS * SEGMENT_SECONDS // 8  # 2,250,000 bytes（約 2.25 MB）

KEY_PREFIX = "videos"


def video_name(video: int) -> str:
    """影片編號 1〜50，1 號最熱門。"""
    return f"v{video:02d}"


def segment_key(video: int, index: int, prefix: str = KEY_PREFIX) -> str:
    """S3 物件 key，也是 nginx 的 URL 路徑（不含開頭的 /）。index 從 0 開始。"""
    return f"{prefix}/{video_name(video)}/seg_{index:03d}.ts"


class ZipfPicker:
    """依 Zipf 分布選片：第 k 熱門的影片被選中的機率與 1 / k^alpha 成正比。"""

    def __init__(self, n: int = N_VIDEOS, alpha: float = ZIPF_ALPHA):
        weights = [1 / k**alpha for k in range(1, n + 1)]
        total = sum(weights)
        self.n = n
        self.probabilities = [w / total for w in weights]
        self._cumulative = list(accumulate(self.probabilities))

    def pick(self, rng: random.Random) -> int:
        """回傳影片編號 1〜n。"""
        i = bisect.bisect_left(self._cumulative, rng.random())
        return min(i, self.n - 1) + 1


def user_rng(seed: int, user_id: int) -> random.Random:
    """每位觀眾一個獨立的亂數產生器。

    同一個 seed 與 user_id 永遠得到同樣的開始時間與選片順序，
    所以 S3、nginx 各組的點播順序完全一樣，和下載快慢無關。
    """
    return random.Random(f"{seed}:{user_id}")


def cache_size_for_segments(segments: int, segment_bytes: int = SEGMENT_BYTES) -> str:
    """快取容量換成 nginx max_size 的寫法（以 KiB 為單位，無條件進位）。

    提案的 112.5 / 225 / 450 MB 是 50 / 100 / 200 段 × 2.25 MB。
    """
    return f"{-(-segments * segment_bytes // 1024)}k"

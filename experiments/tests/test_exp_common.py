import random
from collections import Counter

import pytest
from exp_common import (
    SEGMENT_BYTES,
    SEGMENTS_PER_VIDEO,
    ZipfPicker,
    cache_size_for_segments,
    segment_key,
    user_rng,
)


def test_segment_numbers_match_proposal():
    assert SEGMENT_BYTES == 2_250_000
    assert SEGMENTS_PER_VIDEO == 50


def test_segment_key_layout():
    assert segment_key(1, 0) == "videos/v01/seg_000.ts"
    assert segment_key(50, 9) == "videos/v50/seg_009.ts"


def test_zipf_probabilities():
    picker = ZipfPicker()
    p = picker.probabilities
    assert sum(p) == pytest.approx(1)
    assert all(a > b for a, b in zip(p, p[1:], strict=False))
    # α = 0.8 時第 1 名與第 2 名的機率比是 2^0.8
    assert p[0] / p[1] == pytest.approx(2**0.8)


def test_zipf_sampling_matches_distribution():
    picker = ZipfPicker()
    rng = random.Random(1)
    n = 200_000
    counts = Counter(picker.pick(rng) for _ in range(n))
    assert set(counts) <= set(range(1, 51))
    for video in (1, 2, 10, 50):
        assert counts[video] / n == pytest.approx(picker.probabilities[video - 1], abs=0.005)


def test_same_seed_and_user_gives_same_sequence():
    picker = ZipfPicker()

    def sequence(seed, user):
        rng = user_rng(seed, user)
        return [rng.uniform(0, 6)] + [picker.pick(rng) for _ in range(30)]

    assert sequence(42, 7) == sequence(42, 7)
    assert sequence(42, 7) != sequence(42, 8)
    assert sequence(42, 7) != sequence(43, 7)


def test_cache_size_for_proposal_capacities():
    # 50 / 100 / 200 段 ≈ 112.5 / 225 / 450 MB
    assert cache_size_for_segments(100) == "219727k"  # 225,000,000 / 1024 無條件進位
    assert cache_size_for_segments(50, 1024) == "50k"
    assert cache_size_for_segments(1, 1025) == "2k"

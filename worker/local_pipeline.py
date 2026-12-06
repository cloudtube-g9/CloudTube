"""本機跑一次完整轉檔（不需要 AWS），用的是和 Worker 完全相同的 ffmpeg 指令與播放清單邏輯。

用法：python3 local_pipeline.py <輸入影片> <輸出資料夾> [每段秒數=120]
輸出資料夾裡的 hls/ 就是會上傳到 S3 的內容；可搭配 worker/tools/player.html 播放。
各段在背景平行轉檔，模擬多台 Worker 同時處理。
"""

import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ffmpeg_cmd as ff  # noqa: E402
from playlist import build_master, merge_chunk_playlists  # noqa: E402


def transcode_one(chunk, rends, hls, idx, preset):
    duration = ff.parse_probe(ff.run(ff.probe_cmd(chunk)))["duration"]  # 和 Worker 一樣用實測段長
    ff.run(ff.transcode_cmd(chunk, rends, hls, idx, preset=preset, duration=duration))


def main(src, work, seg=120, preset="veryfast"):
    hls, chunks_dir = os.path.join(work, "hls"), os.path.join(work, "chunks")
    os.makedirs(hls, exist_ok=True)
    os.makedirs(chunks_dir, exist_ok=True)
    t0 = time.time()
    info = ff.parse_probe(ff.run(ff.probe_cmd(src)))
    print(
        f"來源：{info['duration']:.1f}s {info['width']}x{info['height']} 聲音={info['has_audio']}"
    )
    ff.run(ff.thumbnail_cmd(src, os.path.join(hls, "thumb.jpg"), info["duration"]))
    if info["has_audio"]:
        ff.run(ff.audio_cmd(src, os.path.join(hls, "audio")))
    csv_path = os.path.join(work, "chunks.csv")
    ff.run(ff.split_cmd(src, chunks_dir, seg, csv_path))
    chunks = ff.parse_segment_csv(open(csv_path).read())
    rends = ff.choose_renditions(info["width"], info["height"])
    print(f"切割＋聲音：{time.time() - t0:.1f}s，{len(chunks)} 段，畫質 {rends}")

    t1 = time.time()
    with ThreadPoolExecutor(max_workers=len(chunks)) as pool:
        list(
            pool.map(
                lambda c: transcode_one(os.path.join(chunks_dir, c[1]), rends, hls, c[0], preset),
                chunks,
            )
        )
    print(f"transcode wall time: {time.time() - t1:.0f}s, chunks: {len(chunks)}")

    for r in rends:
        texts = [open(os.path.join(hls, r, ff.chunk_playlist_name(i))).read() for i, *_ in chunks]
        open(os.path.join(hls, r, "index.m3u8"), "w").write(merge_chunk_playlists(texts))
    res = {r: ff.output_resolution(info["width"], info["height"], r) for r in rends}
    open(os.path.join(hls, "master.m3u8"), "w").write(build_master(rends, res, info["has_audio"]))
    print(f"done -> {os.path.join(hls, 'master.m3u8')}（總共 {time.time() - t0:.0f}s）")


if __name__ == "__main__":
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    main(
        sys.argv[1],
        sys.argv[2],
        int(sys.argv[3]) if len(sys.argv) > 3 else 120,
        os.environ.get("X264_PRESET", "veryfast"),
    )

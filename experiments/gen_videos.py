"""產生實驗用的 50 部測試影片，切成 HLS，並（可選）上傳到實驗專用的 S3 bucket。

每部 5 分鐘、720p、30 fps、3 Mbps CBR、每段 6 秒（約 2.25 MB），沒有聲音。
畫面是 ffmpeg 內建的測試圖，每部的色調不同。快取看的是網址，內容長什麼樣不影響實驗。

用法（需要 ffmpeg；上傳需要 AWS 憑證，EC2 掛 LabInstanceProfile 即可）：
    uv run python experiments/gen_videos.py --out ~/exp-videos
    uv run python experiments/gen_videos.py --out ~/exp-videos --upload cloudtube-exp-123456789012
只上傳（影片已經產生過）：
    uv run python experiments/gen_videos.py --out ~/exp-videos --skip-encode --upload BUCKET
"""

import argparse
import os
import statistics
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from exp_common import (
    BITRATE_BPS,
    KEY_PREFIX,
    N_VIDEOS,
    SEGMENT_SECONDS,
    SEGMENTS_PER_VIDEO,
    VIDEO_SECONDS,
    video_name,
)

FPS = 30
CONTENT_TYPES = {".ts": "video/mp2t", ".m3u8": "application/vnd.apple.mpegurl"}


def ffmpeg_command(video: int, out_dir: Path, preset: str) -> list[str]:
    rate = str(BITRATE_BPS)
    gop = str(FPS * SEGMENT_SECONDS)  # 每段剛好一個 GOP，切點固定在 6 秒
    return [
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
        "-f", "lavfi",
        "-i", f"testsrc2=size=1280x720:rate={FPS}:duration={VIDEO_SECONDS}",
        "-vf", f"hue=h={video * 7}",
        "-c:v", "libx264", "-preset", preset, "-pix_fmt", "yuv420p",
        # CBR：畫面太簡單時 x264 會補填充資料，讓每段大小接近 3 Mbps × 6 秒
        "-b:v", rate, "-minrate", rate, "-maxrate", rate, "-bufsize", rate,
        "-x264-params", "nal-hrd=cbr:force-cfr=1",
        "-g", gop, "-keyint_min", gop, "-sc_threshold", "0",
        "-an",
        "-f", "hls", "-hls_time", str(SEGMENT_SECONDS), "-hls_playlist_type", "vod",
        "-hls_segment_filename", str(out_dir / "seg_%03d.ts"),
        str(out_dir / "index.m3u8"),
    ]  # fmt: skip


def encode(video: int, root: Path, preset: str) -> list[int]:
    out_dir = root / video_name(video)
    out_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(ffmpeg_command(video, out_dir, preset), check=True)
    sizes = [p.stat().st_size for p in sorted(out_dir.glob("seg_*.ts"))]
    if len(sizes) != SEGMENTS_PER_VIDEO:
        raise RuntimeError(
            f"{video_name(video)} 有 {len(sizes)} 段，應該是 {SEGMENTS_PER_VIDEO} 段"
        )
    print(f"{video_name(video)}: {len(sizes)} 段，平均 {statistics.mean(sizes) / 1e6:.3f} MB")
    return sizes


def upload(root: Path, bucket: str, workers: int) -> None:
    import boto3  # 只在上傳時需要

    s3 = boto3.client("s3", region_name="us-east-1")
    files = sorted(p for p in root.glob("v*/*") if p.suffix in CONTENT_TYPES)
    if not files:
        sys.exit(f"{root} 底下沒有影片，先不要加 --skip-encode")

    def put(path: Path) -> None:
        key = f"{KEY_PREFIX}/{path.parent.name}/{path.name}"
        extra = {"ContentType": CONTENT_TYPES[path.suffix]}
        s3.upload_file(str(path), bucket, key, ExtraArgs=extra)

    with ThreadPoolExecutor(workers) as pool:
        for n, _ in enumerate(pool.map(put, files), 1):
            if n % 250 == 0 or n == len(files):
                print(f"已上傳 {n}/{len(files)}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, required=True, help="影片輸出資料夾")
    parser.add_argument("--count", type=int, default=N_VIDEOS)
    parser.add_argument("--jobs", type=int, default=os.cpu_count() or 1, help="同時轉幾部")
    parser.add_argument("--preset", default="ultrafast", help="x264 preset，畫質不重要，越快越好")
    parser.add_argument("--skip-encode", action="store_true")
    parser.add_argument("--upload", metavar="BUCKET", help="上傳到這個 bucket（us-east-1）")
    args = parser.parse_args()
    root = args.out.expanduser()

    if not args.skip_encode:
        videos = range(1, args.count + 1)
        with ThreadPoolExecutor(args.jobs) as pool:
            all_sizes = [s for sizes in pool.map(lambda v: encode(v, root, args.preset), videos)
                         for s in sizes]  # fmt: skip
        mean = statistics.mean(all_sizes)
        # run_exp1.sh 的 SEG_BYTES 用這個數字，快取容量才會剛好是 50 / 100 / 200 段
        print(f"共 {len(all_sizes)} 段，平均每段 {mean:.0f} bytes（SEG_BYTES={round(mean)}）")

    if args.upload:
        upload(root, args.upload, workers=16)


if __name__ == "__main__":
    main()

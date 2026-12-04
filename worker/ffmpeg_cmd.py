"""ffmpeg / ffprobe 指令組裝與執行。這裡只放純函式，方便單元測試。

所有指令都已在 ffmpeg 6.1 與 c5.large 上驗證（見 worker/docs/design.md 第 3 節）。
"""

import csv
import io
import json
import os
import subprocess

# 畫質階梯：名稱 -> 設定。short 是「短邊」像素，直拍影片也適用。
LADDER = {
    "360p": dict(
        short=360,
        vb="800k",
        maxrate="856k",
        bufsize="1200k",
        level="3.0",
        bandwidth=1_000_000,
        avc="avc1.64001e",
    ),
    "720p": dict(
        short=720,
        vb="2800k",
        maxrate="2996k",
        bufsize="4200k",
        level="3.1",
        bandwidth=3_200_000,
        avc="avc1.64001f",
    ),
    "1080p": dict(
        short=1080,
        vb="5000k",
        maxrate="5350k",
        bufsize="7500k",
        level="4.0",
        bandwidth=5_600_000,
        avc="avc1.640028",
    ),
}
HLS_SEGMENT_SECONDS = 6


class FFmpegError(RuntimeError):
    pass


def run(cmd, timeout=None):
    """執行指令；失敗時把 stderr 最後幾行放進例外訊息（會寫進 DynamoDB 的 error 欄位）。"""
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if proc.returncode != 0:
        tail = "\n".join(proc.stderr.strip().splitlines()[-5:])
        raise FFmpegError(f"{os.path.basename(cmd[0])} exit {proc.returncode}: {tail}")
    return proc.stdout


# ---------- 讀取影片資訊 ----------


def probe_cmd(path):
    return [
        "ffprobe",
        "-v",
        "error",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        path,
    ]


def parse_probe(probe_json):
    """回傳 {duration, width, height, has_audio}；width/height 是「轉正後」的顯示尺寸。"""
    data = json.loads(probe_json) if isinstance(probe_json, str) else probe_json
    streams = data.get("streams", [])
    video = next(
        (
            s
            for s in streams
            if s.get("codec_type") == "video" and not s.get("disposition", {}).get("attached_pic")
        ),
        None,
    )
    if video is None:
        raise FFmpegError("找不到影像軌，檔案可能不是影片或已損壞")
    width, height = int(video["width"]), int(video["height"])
    rotation = 0
    for sd in video.get("side_data_list", []):
        if "rotation" in sd:
            rotation = int(sd["rotation"])
    if "rotate" in video.get("tags", {}):  # 舊版 ffprobe
        rotation = int(video["tags"]["rotate"])
    if abs(rotation) % 180 == 90:
        width, height = height, width
    duration = float(data.get("format", {}).get("duration") or video.get("duration") or 0)
    if duration <= 0:
        raise FFmpegError("無法取得影片長度")
    has_audio = any(s.get("codec_type") == "audio" for s in streams)
    return {"duration": duration, "width": width, "height": height, "has_audio": has_audio}


def choose_renditions(width, height):
    """高於原始解析度的畫質不做；再小的影片至少做 360p。"""
    short = min(width, height)
    picked = [name for name, r in LADDER.items() if r["short"] <= short]
    return picked or ["360p"]


def _even(x):
    return max(2, int(round(x / 2.0)) * 2)


def output_resolution(width, height, rendition):
    """預估輸出尺寸，寫進 master.m3u8 的 RESOLUTION。"""
    short = LADDER[rendition]["short"]
    if width >= height:
        return f"{_even(width * short / height)}x{short}"
    return f"{short}x{_even(height * short / width)}"


# ---------- 縮圖與切割 ----------


def thumbnail_cmd(src, dst, duration):
    at = min(10.0, duration * 0.1)
    return [
        "ffmpeg",
        "-v",
        "error",
        "-y",
        "-ss",
        f"{at:.3f}",
        "-i",
        src,
        "-frames:v",
        "1",
        "-vf",
        "scale=640:-2",
        "-q:v",
        "3",
        dst,
    ]


def split_cmd(src, out_dir, segment_seconds, list_csv):
    """只切影像、不重新編碼，而且「保留原始時間戳」（不加 -reset_timestamps）。

    輸出 {out_dir}/0000.mp4、0001.mp4…
    （檔名即 contracts.md 第 3 節的 chunks/{video_id}/{idx:04d}.mp4）。
    只能在關鍵影格切，所以每段長度略有出入（實際起訖寫在 csv）。
    保留原始時間戳後，每段轉檔時用 -copyts 原樣沿用，各段首尾剛好相接，
    播放清單不需要 #EXT-X-DISCONTINUITY。聲音另外整部一次轉（audio_cmd）。
    """
    return [
        "ffmpeg",
        "-v",
        "error",
        "-y",
        "-i",
        src,
        "-map",
        "0:v:0",
        "-c",
        "copy",
        "-f",
        "segment",
        "-segment_time",
        str(segment_seconds),
        "-segment_list",
        list_csv,
        "-segment_list_type",
        "csv",
        os.path.join(out_dir, "%04d.mp4"),
    ]


AUDIO_BITRATE = "128k"


def audio_cmd(src, out_dir):
    """整部影片的聲音一次轉成 AAC HLS（獨立音軌）。

    為什麼不跟著影像切段：每段各自編碼 AAC，開頭都有編碼器預熱、切點也不在音框邊界，
    段與段之間會出現幾十毫秒的空隙，播放時交界處會「頓一下」。聲音編碼很快
    （c5.large 上遠快於即時），整部一次轉不會拖慢流程。
    """
    os.makedirs(out_dir, exist_ok=True)
    return [
        "ffmpeg",
        "-v",
        "error",
        "-y",
        "-copyts",
        "-i",
        src,
        "-map",
        "0:a:0",
        "-vn",
        "-c:a",
        "aac",
        "-b:a",
        AUDIO_BITRATE,
        "-ac",
        "2",
        "-ar",
        "48000",
        "-f",
        "hls",
        "-hls_time",
        str(HLS_SEGMENT_SECONDS),
        "-hls_playlist_type",
        "vod",
        "-hls_segment_filename",
        os.path.join(out_dir, "a_%04d.ts"),
        os.path.join(out_dir, "index.m3u8"),
    ]


def parse_segment_csv(text):
    """ffmpeg segment csv：檔名,起點,終點 -> [(idx, 檔名, 起點, 長度)]，依段號排序。"""
    rows = []
    for row in csv.reader(io.StringIO(text)):
        if len(row) < 2 or not row[0]:
            continue
        name = row[0]
        idx = int(os.path.splitext(os.path.basename(name))[0])
        start = float(row[1])
        end = float(row[2]) if len(row) > 2 and row[2] else start
        rows.append((idx, name, start, max(0.0, end - start)))
    rows.sort()
    if not rows:
        raise FFmpegError("切割結果是空的")
    for expected, (idx, *_rest) in enumerate(rows):
        if idx != expected:
            raise FFmpegError(f"切割結果段號不連續：缺第 {expected} 段")
    return rows


# ---------- 分段轉檔 ----------


def keyframe_expr(duration=None, tail=2.0):
    """每 6 秒強制一個關鍵影格；但每段最後 tail 秒內不再插，
    零頭才會併進前一個片段，不會在每段結尾多出一個 0.x 秒的小片段。"""
    expr = f"gte(t,n_forced*{HLS_SEGMENT_SECONDS})"
    if duration and duration > tail:
        expr += f"*lt(t,{duration - tail:.3f})"
    return "expr:" + expr


def chunk_playlist_name(idx):
    return f"c{idx:04d}.m3u8"


def transcode_cmd(chunk_path, renditions, out_dir, idx, preset="veryfast", duration=None):
    """只轉影像：一次解碼，用 split 濾鏡同時輸出多種畫質的 HLS。

    -copyts 沿用切割時保留的原始時間戳，各段在整部影片時間軸上首尾相接。
    輸出：{out_dir}/{rend}/c{idx:04d}_{k:03d}.ts 與 {out_dir}/{rend}/c{idx:04d}.m3u8
    （contracts.md 第 3 節的檔名）
    """
    n = len(renditions)
    graph = f"[0:v]split={n}" + "".join(f"[s{i}]" for i in range(n)) + ";"
    parts = []
    for i, rend in enumerate(renditions):
        s = LADDER[rend]["short"]
        # 短邊縮到 s；ffmpeg 解碼時已依旋轉資訊自動轉正；一律轉 8-bit 4:2:0（瀏覽器才播得動）
        parts.append(
            f"[s{i}]scale='if(gt(iw,ih),-2,{s})':'if(gt(iw,ih),{s},-2)',format=yuv420p[v{i}]"
        )
    graph += ";".join(parts)

    cmd = ["ffmpeg", "-v", "error", "-y", "-copyts", "-i", chunk_path, "-filter_complex", graph]
    tag = f"{idx:04d}"
    for i, rend in enumerate(renditions):
        r = LADDER[rend]
        rdir = os.path.join(out_dir, rend)
        os.makedirs(rdir, exist_ok=True)
        cmd += [
            "-map",
            f"[v{i}]",
            "-an",
            "-c:v",
            "libx264",
            "-preset",
            preset,
            "-profile:v",
            "high",
            "-level:v",
            r["level"],
            "-b:v",
            r["vb"],
            "-maxrate",
            r["maxrate"],
            "-bufsize",
            r["bufsize"],
            # 每 6 秒強制關鍵影格、關閉場景偵測：三種畫質切在同樣位置，才能無縫切換
            "-force_key_frames",
            keyframe_expr(duration),
            "-sc_threshold",
            "0",
            "-f",
            "hls",
            "-hls_time",
            str(HLS_SEGMENT_SECONDS),
            "-hls_playlist_type",
            "vod",
            "-hls_segment_filename",
            os.path.join(rdir, f"c{tag}_%03d.ts"),
            os.path.join(rdir, chunk_playlist_name(idx)),
        ]
    return cmd

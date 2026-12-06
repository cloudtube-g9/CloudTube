"""分段任務：下載第 i 段 -> 一次解碼輸出多種畫質 HLS -> 上傳 -> 完成計數 -> 最後一段觸發收尾。"""

import glob
import json
import os
import time

import ffmpeg_cmd as ff
from common import FAILED, READY, chunk_playlist_key, hls_key, is_conditional_failure, log
from finalize import finalize


def handle_chunk(ctx, body):
    cfg = ctx.cfg
    msg = json.loads(body)
    vid, idx = msg["video_id"], int(msg["idx"])  # 訊息格式見 contracts.md 第 5 節

    item = ctx.get_video(vid)
    if not item:
        log.info("video %s 已不存在（可能被刪除），略過第 %d 段", vid, idx)
        return
    if item.get("status") in (READY, FAILED):
        log.info("video %s 狀態 %s，略過第 %d 段", vid, item["status"], idx)
        return

    renditions = list(item["renditions"])  # 切割時寫進 DynamoDB
    t0 = time.time()
    with ctx.workdir(f"chunk-{vid}-{idx}") as tmp:
        src = os.path.join(tmp, "chunk.mp4")
        ctx.download(cfg.raw_bucket, msg["chunk_key"], src)
        # 段長用 ffprobe 量（切割 csv 的起點可能有幾十毫秒誤差），用來避免結尾出現小片段
        duration = ff.parse_probe(ff.run(ff.probe_cmd(src)))["duration"]
        out = os.path.join(tmp, "out")
        ff.run(
            ff.transcode_cmd(src, renditions, out, idx, preset=cfg.x264_preset, duration=duration)
        )
        os.remove(src)

        # 先傳片段、再傳播放清單：收尾時讀到的播放清單，引用的片段一定已經存在
        ts_files, playlists = [], []
        for rend in renditions:
            rdir = os.path.join(out, rend)
            ts_files += [
                (p, hls_key(vid, rend, os.path.basename(p)))
                for p in sorted(glob.glob(os.path.join(rdir, "*.ts")))
            ]
            pl = os.path.join(rdir, ff.chunk_playlist_name(idx))
            if not os.path.exists(pl):
                raise ff.FFmpegError(f"{rend} 沒有產生播放清單")
            playlists.append((pl, chunk_playlist_key(vid, rend, idx)))
        if not ts_files:
            raise ff.FFmpegError("轉檔沒有產生任何片段")
        ctx.upload_many(ts_files, cfg.hls_bucket)
        ctx.upload_many(playlists, cfg.hls_bucket)  # 每段播放清單也放 hls 桶（第 3 節）

    elapsed = time.time() - t0
    ctx.metrics.put("ChunkTranscodeSeconds", elapsed, unit="Seconds")
    ctx.metrics.put("ChunksCompleted", 1)

    # 完成計數：把段號加進集合（同一段做兩次也只算一次）
    try:
        resp = ctx.table.update_item(
            Key={"video_id": vid},
            UpdateExpression="ADD done_chunks :i",
            ConditionExpression="attribute_exists(video_id) AND #s <> :failed",
            ExpressionAttributeNames={"#s": "status"},
            ExpressionAttributeValues={":i": {idx}, ":failed": FAILED},
            ReturnValues="ALL_NEW",
        )
    except Exception as e:  # noqa: BLE001
        if is_conditional_failure(e):
            log.info("video %s 已失敗或不存在，不再計數", vid)
            return
        raise
    item = resp["Attributes"]
    done, total = len(item.get("done_chunks", ())), int(item["total_chunks"])
    log.info("video %s 第 %d 段完成（%.1fs），進度 %d/%d", vid, idx, elapsed, done, total)
    if done >= total and item.get("status") != READY:
        finalize(ctx, vid, item)

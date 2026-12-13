"""切割任務：S3 上傳事件 -> 讀影片資訊、縮圖、切 N 段 -> 送出 N 則分段任務。"""

import json
import os
import time
from decimal import Decimal

import ffmpeg_cmd as ff
from common import (
    FINALIZING,
    READY,
    SPLITTING,
    TRANSCODING,
    UPLOADING,
    chunk_key,
    hls_key,
    is_conditional_failure,
    log,
    now_iso,
    parse_s3_event,
    video_id_from_upload_key,
)


def handle_split(ctx, body):
    """處理一則切割佇列訊息。成功（或可安全略過）就正常回傳，讓呼叫端刪訊息。"""
    events = parse_s3_event(body)
    if not events:
        log.info("略過 S3 TestEvent / 非建立事件")
        return
    for bucket, key in events:
        vid = video_id_from_upload_key(key)
        if not vid:
            log.warning("略過不符合 uploads/{video_id}/source 格式的 key：%s", key)
            continue
        split_one(ctx, bucket, key, vid)


def _start(ctx, vid, key):
    """標記 SPLITTING。回傳 False 代表應略過：項目不存在（Web 沒建或已刪除）或已完成。

    依 contracts.md 第 4 節，項目由 Web 建立，Worker 只更新、不建立。
    """
    try:
        ctx.table.update_item(
            Key={"video_id": vid},
            UpdateExpression="SET #s = :splitting, split_at = :t",
            ConditionExpression="attribute_exists(video_id) AND #s IN (:uploading, :splitting)",
            ExpressionAttributeNames={"#s": "status"},
            ExpressionAttributeValues={
                ":splitting": SPLITTING,
                ":uploading": UPLOADING,
                ":t": now_iso(),
            },
        )
        return True
    except Exception as e:  # noqa: BLE001
        if not is_conditional_failure(e):
            raise
    item = ctx.get_video(vid)
    if not item:
        log.info("video %s 在 DynamoDB 不存在（未建立或已刪除），略過切割", vid)
        return False
    status = item.get("status")
    if status in (TRANSCODING, FINALIZING):
        # 上一次切割做到一半就掛了（可能還沒送完分段任務）：重做一次，結果相同、不改狀態
        log.info("video %s 狀態 %s，重做切割（冪等）", vid, status)
        return True
    log.info("video %s 狀態 %s，略過切割", vid, status)
    return False


GB = 1024**3


def space_needed(source_bytes):
    """切割時同時要放原始檔與所有分段（影像約等於原始檔），再加 256 MB 給聲音、縮圖。"""
    return 2 * source_bytes + 256 * 1024**2


def check_space(ctx, bucket, key):
    """空間不夠就丟出看得懂的錯誤（會寫進 DynamoDB 的 error），不要讓 ffmpeg 寫到一半才失敗。

    Amazon Linux 2023 的 /tmp 是記憶體（c5.large 約 1.9 GB），大影片要把 TMP_ROOT 設到
    /var/tmp/cloudtube（見 worker/docs/contract-proposals.md P7）。
    """
    size = ctx.s3.head_object(Bucket=bucket, Key=key)["ContentLength"]
    need, free = space_needed(size), ctx.free_bytes()
    if free < need:
        raise RuntimeError(
            f"暫存空間不足：影片 {size / GB:.2f} GB 需要約 {need / GB:.2f} GB，"
            f"TMP_ROOT={ctx.cfg.tmp_root} 只剩 {free / GB:.2f} GB"
        )


def split_one(ctx, bucket, key, vid):
    cfg = ctx.cfg
    if not _start(ctx, vid, key):
        return
    check_space(ctx, bucket, key)
    t0 = time.time()
    with ctx.workdir(f"split-{vid}") as tmp:
        src = os.path.join(tmp, "source")  # 約定的 key 沒有副檔名，ffprobe 會自己判斷格式
        ctx.download(bucket, key, src)

        info = ff.parse_probe(ff.run(ff.probe_cmd(src)))  # 壞檔在這裡丟例外 -> 重試 -> DLQ
        log.info(
            "video %s: %.1fs %dx%d audio=%s",
            vid,
            info["duration"],
            info["width"],
            info["height"],
            info["has_audio"],
        )

        thumb = os.path.join(tmp, "thumb.jpg")
        try:
            ff.run(ff.thumbnail_cmd(src, thumb, info["duration"]))
            ctx.upload(thumb, cfg.hls_bucket, hls_key(vid, "thumb.jpg"))
            thumb_key = hls_key(vid, "thumb.jpg")
        except ff.FFmpegError as e:  # 縮圖失敗不影響轉檔
            log.warning("video %s 縮圖失敗：%s", vid, e)
            thumb_key = None

        # 聲音整部一次轉成獨立音軌（不跟著影像切段，交界處才不會頓一下）
        audio_seconds = 0.0
        if info["has_audio"]:
            ta = time.time()
            audio_dir = os.path.join(tmp, "audio")
            ff.run(ff.audio_cmd(src, audio_dir))
            ctx.upload_many(
                [
                    (os.path.join(audio_dir, f), hls_key(vid, "audio", f))
                    for f in sorted(os.listdir(audio_dir))
                    if f.endswith(".ts")
                ],
                cfg.hls_bucket,
            )
            # 播放清單最後傳：引用的片段一定已經存在
            ctx.upload(
                os.path.join(audio_dir, "index.m3u8"),
                cfg.hls_bucket,
                hls_key(vid, "audio", "index.m3u8"),
            )
            audio_seconds = time.time() - ta

        chunk_dir = os.path.join(tmp, "chunks")
        os.makedirs(chunk_dir)
        list_csv = os.path.join(tmp, "chunks.csv")
        ff.run(ff.split_cmd(src, chunk_dir, cfg.chunk_seconds, list_csv))
        os.remove(src)  # 省磁碟
        with open(list_csv) as f:
            chunks = ff.parse_segment_csv(f.read())

        ctx.upload_many(
            [(os.path.join(chunk_dir, name), chunk_key(vid, idx)) for idx, name, _, _ in chunks],
            cfg.raw_bucket,
        )

    renditions = ff.choose_renditions(info["width"], info["height"])
    resolutions = {r: ff.output_resolution(info["width"], info["height"], r) for r in renditions}
    total = len(chunks)

    # 先寫 total_chunks，再送分段任務：否則某段可能在 total 寫入前就完成，判斷會出錯
    values = {
        ":tr": TRANSCODING,
        ":n": total,
        ":rs": renditions,
        ":res": resolutions,
        ":d": Decimal(f"{info['duration']:.3f}"),  # DynamoDB 不收 float
        ":w": info["width"],
        ":h": info["height"],
        ":a": info["has_audio"],
        ":ready": READY,
    }
    expr = (
        "SET #s = :tr, total_chunks = :n, renditions = :rs, resolutions = :res, "
        "duration_sec = :d, width = :w, height = :h, has_audio = :a"
    )
    if thumb_key:
        expr += ", thumbnail_key = :th"
        values[":th"] = thumb_key
    try:
        ctx.table.update_item(
            Key={"video_id": vid},
            UpdateExpression=expr,
            ConditionExpression="attribute_exists(video_id) AND #s <> :ready",
            ExpressionAttributeNames={"#s": "status"},
            ExpressionAttributeValues=values,
        )
    except Exception as e:  # noqa: BLE001
        if is_conditional_failure(e):
            log.info("video %s 切割期間被刪除或已完成，不送分段任務", vid)
            return
        raise

    # 訊息格式依 contracts.md 第 5 節；畫質、段長由轉檔端從 DynamoDB / ffprobe 取得
    messages = [
        {"video_id": vid, "idx": idx, "total_chunks": total, "chunk_key": chunk_key(vid, idx)}
        for idx, *_ in chunks
    ]
    send_chunk_tasks(ctx, messages)

    elapsed = time.time() - t0
    ctx.metrics.put("SplitSeconds", elapsed, unit="Seconds")
    log.info(
        "video %s 切成 %d 段，耗時 %.1fs（其中聲音 %.1fs）", vid, total, elapsed, audio_seconds
    )


def send_chunk_tasks(ctx, messages):
    for i in range(0, len(messages), 10):  # SQS 每批最多 10 則
        batch = messages[i : i + 10]
        resp = ctx.sqs.send_message_batch(
            QueueUrl=ctx.cfg.transcode_queue_url,
            Entries=[{"Id": f"c{m['idx']}", "MessageBody": json.dumps(m)} for m in batch],
        )
        if resp.get("Failed"):
            raise RuntimeError(f"送出分段任務失敗：{resp['Failed']}")

"""收尾：所有段都完成後，串接播放清單、寫 master.m3u8、標記 READY。

冪等：輸出固定，兩台同時收尾也只是寫出一樣的檔案，所以不需要鎖。
"""

import datetime
import time
from concurrent.futures import ThreadPoolExecutor

from common import (
    FINALIZING,
    READY,
    TRANSCODING,
    chunk_playlist_key,
    hls_key,
    is_conditional_failure,
    log,
    now_iso,
    parse_iso,
)
from playlist import build_master, merge_chunk_playlists


def finalize(ctx, vid, item):
    cfg = ctx.cfg
    total = int(item["total_chunks"])
    renditions = list(item["renditions"])
    resolutions = {k: str(v) for k, v in (item.get("resolutions") or {}).items()}
    has_audio = bool(item.get("has_audio", True))
    t0 = time.time()

    try:
        ctx.table.update_item(
            Key={"video_id": vid},
            UpdateExpression="SET #s = :fin",
            ConditionExpression="attribute_exists(video_id) AND #s IN (:tr, :fin)",
            ExpressionAttributeNames={"#s": "status"},
            ExpressionAttributeValues={":fin": FINALIZING, ":tr": TRANSCODING},
        )
    except Exception as e:  # noqa: BLE001
        if is_conditional_failure(e):
            log.info("video %s 已不在轉檔中，略過收尾", vid)
            return
        raise

    with ThreadPoolExecutor(max_workers=8) as pool:
        for rend in renditions:
            keys = [chunk_playlist_key(vid, rend, i) for i in range(total)]
            texts = list(pool.map(lambda k: ctx.get_text(cfg.hls_bucket, k), keys))
            ctx.put_text(
                cfg.hls_bucket, hls_key(vid, rend, "index.m3u8"), merge_chunk_playlists(texts)
            )
    master_key = hls_key(vid, "master.m3u8")
    ctx.put_text(cfg.hls_bucket, master_key, build_master(renditions, resolutions, has_audio))

    ready_at = now_iso()
    try:
        ctx.table.update_item(
            Key={"video_id": vid},
            UpdateExpression="SET #s = :ready, hls_master_key = :m, ready_at = :t",
            ConditionExpression="attribute_exists(video_id) AND #s = :fin",
            ExpressionAttributeNames={"#s": "status"},
            ExpressionAttributeValues={
                ":ready": READY,
                ":fin": FINALIZING,
                ":m": master_key,
                ":t": ready_at,
            },
        )
    except Exception as e:  # noqa: BLE001
        if is_conditional_failure(e):  # 另一台已經收尾完成
            return
        raise

    ctx.metrics.put("VideosReady", 1)
    # created_at 由 Web 建立項目時寫入（contracts.md 第 4 節），代表使用者開始上傳的時間
    start = parse_iso(item.get("created_at")) or parse_iso(item.get("split_at"))
    if start:
        e2e = (datetime.datetime.now(datetime.UTC) - start).total_seconds()
        ctx.metrics.put("VideoEndToEndSeconds", e2e, unit="Seconds")
    log.info(
        "video %s READY（%d 段 × %d 種畫質，收尾 %.1fs）",
        vid,
        total,
        len(renditions),
        time.time() - t0,
    )

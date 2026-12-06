"""DLQ 清掃：把進了 DLQ 的影片標記為 FAILED。

為什麼需要：Worker 整台掛掉時沒有程式能標記失敗，訊息逾時 3 次後被 SQS 移到 DLQ。
做法：定期收 DLQ 訊息、標記 FAILED，但「不刪訊息」，只把可見逾時設成 12 小時。
DLQ 訊息數因此維持 > 0，儀表板與警報看得到；保留期 14 天，可事後除錯。
"""

import logging
import threading

from common import video_ids_of_message

log = logging.getLogger("cloudtube.dlq")
HIDE_SECONDS = 12 * 3600


def sweep_once(ctx):
    cfg = ctx.cfg
    marked = 0
    for kind, url in (("split", cfg.split_dlq_url), ("transcode", cfg.transcode_dlq_url)):
        if not url:
            continue
        resp = ctx.sqs.receive_message(
            QueueUrl=url, MaxNumberOfMessages=10, WaitTimeSeconds=0, VisibilityTimeout=HIDE_SECONDS
        )
        for msg in resp.get("Messages", []):
            for vid in video_ids_of_message(kind, msg["Body"]):
                if ctx.mark_failed(vid, f"{kind} 任務失敗 {cfg.max_receive} 次，已移到 DLQ"):
                    marked += 1
    return marked


class DLQSweeper(threading.Thread):
    def __init__(self, ctx, stop_event):
        super().__init__(name="dlq-sweeper", daemon=True)
        self.ctx, self.stop_event = ctx, stop_event

    def run(self):
        while True:
            try:
                sweep_once(self.ctx)
            except Exception:  # noqa: BLE001
                log.exception("DLQ 清掃失敗")
            if self.stop_event.wait(self.ctx.cfg.dlq_sweep_seconds):
                return

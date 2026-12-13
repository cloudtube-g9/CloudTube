"""DLQ 清掃：把進了 DLQ 的影片標記為 FAILED。

為什麼需要：Worker 整台掛掉時沒有程式能標記失敗，訊息逾時 3 次後被 SQS 移到 DLQ。
做法：定期收 DLQ 訊息、標記 FAILED，但「不刪訊息」，只把可見逾時設成 12 小時。
DLQ 訊息數因此維持 > 0，儀表板與警報看得到；保留期 14 天，可事後除錯。

DLQ 的網址：有設 SPLIT_DLQ_URL / TRANSCODE_DLQ_URL 就用；沒設（正式環境的
/etc/cloudtube.env 沒有這兩個變數，SPEC DEP-03.2）就從主佇列的 RedrivePolicy 找。
"""

import json
import logging
import threading

from common import video_ids_of_message

log = logging.getLogger("cloudtube.dlq")
HIDE_SECONDS = 12 * 3600


def dlq_url_of(sqs, queue_url):
    """從主佇列的 RedrivePolicy 找出 DLQ 的網址；沒設定 redrive 就回傳空字串。"""
    attrs = sqs.get_queue_attributes(QueueUrl=queue_url, AttributeNames=["RedrivePolicy"])
    policy = attrs.get("Attributes", {}).get("RedrivePolicy")
    if not policy:
        return ""
    arn = json.loads(policy)["deadLetterTargetArn"]  # arn:aws:sqs:{region}:{account}:{name}
    _, _, _, _, account, name = arn.split(":", 5)
    return sqs.get_queue_url(QueueName=name, QueueOwnerAWSAccountId=account)["QueueUrl"]


def resolve_dlq_urls(ctx):
    """回傳 [(kind, dlq_url)]。找不到的 DLQ 會略過並寫 log，不影響轉檔。"""
    cfg = ctx.cfg
    out = []
    for kind, explicit, main in (
        ("split", cfg.split_dlq_url, cfg.split_queue_url),
        ("transcode", cfg.transcode_dlq_url, cfg.transcode_queue_url),
    ):
        url = explicit
        if not url:
            try:
                url = dlq_url_of(ctx.sqs, main)
            except Exception as e:  # noqa: BLE001
                log.warning("找不到 %s 的 DLQ（%s），這個 DLQ 不清掃", kind, e)
                continue
        if url:
            out.append((kind, url))
        else:
            log.warning("%s 佇列沒有設定 DLQ（RedrivePolicy），這個 DLQ 不清掃", kind)
    return out


def sweep_once(ctx, dlqs=None):
    cfg = ctx.cfg
    marked = 0
    for kind, url in resolve_dlq_urls(ctx) if dlqs is None else dlqs:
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
        dlqs = None
        while True:
            try:
                if dlqs is None:  # 只查一次 DLQ 網址；查詢失敗下一輪再試
                    dlqs = resolve_dlq_urls(self.ctx)
                    log.info("DLQ 清掃：%s", ", ".join(f"{k}={u}" for k, u in dlqs) or "沒有 DLQ")
                sweep_once(self.ctx, dlqs)
            except Exception:  # noqa: BLE001
                log.exception("DLQ 清掃失敗")
            if self.stop_event.wait(self.ctx.cfg.dlq_sweep_seconds):
                return

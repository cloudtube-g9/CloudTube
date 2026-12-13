"""CloudTube 轉檔 Worker 主程式。

輪流拉兩個佇列（切割優先）：
  split 佇列：S3 上傳事件 -> split.handle_split
  transcode 佇列：分段任務 -> transcode.handle_chunk（最後一段會觸發 finalize）
成功才刪訊息；失敗不刪，交給 SQS 重試，第 3 次失敗後由 redrive 移到 DLQ。

執行（在 repo 根目錄，例如 /opt/cloudtube）：
  set -a; . /etc/cloudtube.env; set +a; .venv/bin/python -m worker
正式環境由 systemd（deploy/cloudtube-worker.service）啟動。
"""

import getpass
import logging
import os
import shutil
import signal
import sys
import threading
import urllib.request

import boto3
from botocore.exceptions import ClientError

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from common import Context, log, video_ids_of_message  # noqa: E402
from config import Config  # noqa: E402
from dlq_sweeper import DLQSweeper  # noqa: E402
from split import handle_split  # noqa: E402
from transcode import handle_chunk  # noqa: E402

HANDLERS = {"split": handle_split, "transcode": handle_chunk}


class Heartbeat:
    """處理期間定期延長訊息的可見逾時，避免轉得比預期慢時被別台重複領走。"""

    def __init__(self, sqs, queue_url, receipt, every, extend_to):
        self.sqs, self.url, self.receipt = sqs, queue_url, receipt
        self.every, self.extend_to = every, extend_to
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, name="heartbeat", daemon=True)

    def _loop(self):
        while not self._stop.wait(self.every):
            try:
                self.sqs.change_message_visibility(
                    QueueUrl=self.url, ReceiptHandle=self.receipt, VisibilityTimeout=self.extend_to
                )
            except Exception:  # noqa: BLE001
                log.exception("心跳延長可見逾時失敗")

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *exc):
        self._stop.set()
        self._thread.join(timeout=5)


class ScaleInProtection:
    """處理任務時開啟縮減保護，ASG 縮減時不會關掉正在轉檔的機器。

    不在 ASG 裡（例如第 1 週的開發機）或 LabRole 沒有權限時自動停用。
    """

    def __init__(self, session, enabled):
        self.enabled = False
        if not enabled:
            return
        try:
            self.instance_id = self._instance_id()
            self.asg = session.client("autoscaling")
            resp = self.asg.describe_auto_scaling_instances(InstanceIds=[self.instance_id])
            groups = resp.get("AutoScalingInstances", [])
            if not groups:
                log.info("這台不在 Auto Scaling Group 裡，不使用縮減保護")
                return
            self.group = groups[0]["AutoScalingGroupName"]
            self.enabled = True
            log.info("縮減保護啟用：%s / %s", self.group, self.instance_id)
        except Exception as e:  # noqa: BLE001
            log.info("縮減保護停用：%s", e)

    @staticmethod
    def _instance_id():
        base = "http://169.254.169.254/latest"
        req = urllib.request.Request(
            f"{base}/api/token",
            method="PUT",
            headers={"X-aws-ec2-metadata-token-ttl-seconds": "300"},
        )
        token = urllib.request.urlopen(req, timeout=2).read().decode()
        req = urllib.request.Request(
            f"{base}/meta-data/instance-id", headers={"X-aws-ec2-metadata-token": token}
        )
        return urllib.request.urlopen(req, timeout=2).read().decode()

    def set(self, on):
        if not self.enabled:
            return
        try:
            self.asg.set_instance_protection(
                InstanceIds=[self.instance_id],
                AutoScalingGroupName=self.group,
                ProtectedFromScaleIn=on,
            )
        except ClientError as e:
            code = e.response["Error"]["Code"]
            if code in ("AccessDenied", "AccessDeniedException", "UnauthorizedOperation"):
                log.warning("沒有 SetInstanceProtection 權限，停用縮減保護")
                self.enabled = False
            else:
                log.warning("設定縮減保護失敗：%s", e)


class Worker:
    def __init__(self, ctx, protection=None):
        self.ctx = ctx
        self.protection = protection
        self.stop = threading.Event()
        cfg = ctx.cfg
        self.queues = [("split", cfg.split_queue_url), ("transcode", cfg.transcode_queue_url)]

    def _receive(self, url, wait):
        resp = self.ctx.sqs.receive_message(
            QueueUrl=url,
            MaxNumberOfMessages=1,
            WaitTimeSeconds=wait,
            AttributeNames=["ApproximateReceiveCount"],
        )
        msgs = resp.get("Messages")
        return msgs[0] if msgs else None

    def poll_once(self, chunk_wait=19):
        """拉一則訊息並處理。有處理到回傳 True。切割佇列優先（短輪詢 1 秒）。"""
        (k1, u1), (k2, u2) = self.queues
        msg = self._receive(u1, 1)
        kind, url = k1, u1
        if msg is None:
            msg = self._receive(u2, chunk_wait)
            kind, url = k2, u2
        if msg is None:
            return False
        self.process(kind, url, msg)
        return True

    def process(self, kind, url, msg):
        cfg, sqs = self.ctx.cfg, self.ctx.sqs
        receipt = msg["ReceiptHandle"]
        attempt = int(msg.get("Attributes", {}).get("ApproximateReceiveCount", "1"))
        log.info("收到 %s 任務（第 %d 次嘗試）", kind, attempt)
        if self.protection:
            self.protection.set(True)
        try:
            with Heartbeat(sqs, url, receipt, cfg.heartbeat_seconds, cfg.heartbeat_extend_to):
                HANDLERS[kind](self.ctx, msg["Body"])
            sqs.delete_message(QueueUrl=url, ReceiptHandle=receipt)
        except Exception as e:  # noqa: BLE001
            log.exception("%s 任務失敗（第 %d 次）", kind, attempt)
            self.ctx.metrics.put("TaskFailures", 1)
            self.ctx.metrics.put("TaskFailures", 1, Queue=kind)
            if attempt >= cfg.max_receive:
                for vid in video_ids_of_message(kind, msg["Body"]):
                    self.ctx.mark_failed(vid, f"{type(e).__name__}: {e}")
            try:  # 不刪訊息；縮短可見逾時，讓別台快點重試（或快點移到 DLQ）
                sqs.change_message_visibility(
                    QueueUrl=url, ReceiptHandle=receipt, VisibilityTimeout=cfg.retry_delay_seconds
                )
            except Exception:  # noqa: BLE001
                log.exception("縮短可見逾時失敗")
        finally:
            if self.protection:
                self.protection.set(False)

    def check_tmp_root(self):
        """暫存資料夾寫不進去時馬上結束，不要領了任務才失敗、把影片送進 DLQ。"""
        tmp_root = self.ctx.cfg.tmp_root
        try:
            with self.ctx.workdir("check"):
                pass
        except OSError as e:
            user = getpass.getuser()
            log.error("暫存資料夾 %s 無法寫入（使用者 %s）：%s", tmp_root, user, e)
            raise SystemExit(
                f"暫存資料夾 {tmp_root} 無法寫入；請執行 "
                f"sudo install -d -o {user} -g {user} {tmp_root}，"
                f"或刪掉別的使用者建立的舊資料夾"
            ) from e

    def run_forever(self):
        self.check_tmp_root()
        DLQSweeper(self.ctx, self.stop).start()
        log.info("Worker 開始：split=%s transcode=%s", *(u for _, u in self.queues))
        free_gb = self.ctx.free_bytes() / 1024**3
        log.info("暫存資料夾 %s 剩餘 %.1f GB", self.ctx.cfg.tmp_root, free_gb)
        if free_gb < 4:
            log.warning("暫存空間偏小，大影片會切割失敗；可把 TMP_ROOT 設到 /var/tmp/cloudtube")
        while not self.stop.is_set():
            try:
                self.poll_once()
            except Exception:  # noqa: BLE001  例如網路暫時斷線
                log.exception("輪詢失敗，5 秒後重試")
                self.stop.wait(5)
        log.info("Worker 結束")


def main():
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO"),
        format="%(asctime)s %(levelname)s %(threadName)s %(message)s",
    )
    logging.getLogger("botocore").setLevel(logging.WARNING)
    for tool in ("ffmpeg", "ffprobe"):
        if not shutil.which(tool):
            sys.exit(f"找不到 {tool}，請先安裝（見 worker/docs/design.md 第 14 節步驟 1-4）")

    cfg = Config.from_env()
    session = boto3.session.Session(region_name=cfg.region)
    metrics = None
    if cfg.enable_metrics:
        from metrics import Metrics

        metrics = Metrics(session, cfg.metrics_namespace)
    ctx = Context(cfg, session=session, metrics=metrics)
    worker = Worker(ctx, ScaleInProtection(session, cfg.enable_scale_in_protection))

    def on_signal(signum, _frame):
        log.info("收到訊號 %s，做完目前的任務就結束", signum)
        worker.stop.set()

    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)

    try:
        worker.run_forever()
    finally:
        if metrics:
            metrics.close()


if __name__ == "__main__":
    main()

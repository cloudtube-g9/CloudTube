"""Worker 設定：全部從環境變數讀。

變數名稱依照 docs/contracts.md 第 7 節。EC2 上由組員 A 的範本寫進 /etc/cloudtube.env，
本機開發時從 .env 或 worker/dev/dev-setup.sh 產生的檔案讀。
"""

import os
from dataclasses import dataclass

ENV_FILE = "/etc/cloudtube.env"


def _env(name, default=None, required=False):
    value = os.environ.get(name, default)
    if required and not value:
        raise RuntimeError(f"缺少環境變數 {name}（請檢查 {ENV_FILE}）")
    return value


@dataclass(frozen=True)
class Config:
    region: str
    raw_bucket: str
    hls_bucket: str
    table: str
    split_queue_url: str
    transcode_queue_url: str
    split_dlq_url: str = ""
    transcode_dlq_url: str = ""
    chunk_seconds: int = 120
    max_receive: int = 3  # 要和佇列 RedrivePolicy 的 maxReceiveCount 一致
    retry_delay_seconds: int = 30  # 失敗後多久讓別台重試
    heartbeat_seconds: int = 60  # 多久延長一次可見逾時
    heartbeat_extend_to: int = 300  # 每次延長成幾秒
    tmp_root: str = "/tmp/cloudtube"  # contracts.md 第 7 節：暫存檔寫到 /tmp
    metrics_namespace: str = "CloudTube/Transcode"
    enable_metrics: bool = True
    enable_scale_in_protection: bool = True
    dlq_sweep_seconds: int = 60
    x264_preset: str = "veryfast"

    @classmethod
    def from_env(cls):
        return cls(
            region=_env("AWS_REGION", "us-east-1"),
            raw_bucket=_env("RAW_BUCKET", required=True),
            hls_bucket=_env("HLS_BUCKET", required=True),
            table=_env("VIDEOS_TABLE", required=True),
            split_queue_url=_env("SPLIT_QUEUE_URL", required=True),
            transcode_queue_url=_env("TRANSCODE_QUEUE_URL", required=True),
            # 以下為 C 提議加進 contracts.md 第 7 節的變數；沒設就停用 DLQ 清掃
            split_dlq_url=_env("SPLIT_DLQ_URL", ""),
            transcode_dlq_url=_env("TRANSCODE_DLQ_URL", ""),
            chunk_seconds=int(_env("CHUNK_SECONDS", "120")),
            # 以下是 Worker 內部的調整參數，不在 contracts.md 範圍
            max_receive=int(_env("MAX_RECEIVE", "3")),
            retry_delay_seconds=int(_env("RETRY_DELAY_SECONDS", "30")),
            heartbeat_seconds=int(_env("HEARTBEAT_SECONDS", "60")),
            heartbeat_extend_to=int(_env("HEARTBEAT_EXTEND_TO", "300")),
            tmp_root=_env("TMP_ROOT", "/tmp/cloudtube"),
            metrics_namespace=_env("METRICS_NAMESPACE", "CloudTube/Transcode"),
            enable_metrics=_env("ENABLE_METRICS", "1") == "1",
            enable_scale_in_protection=_env("ENABLE_SCALE_IN_PROTECTION", "1") == "1",
            dlq_sweep_seconds=int(_env("DLQ_SWEEP_SECONDS", "60")),
            x264_preset=_env("X264_PRESET", "veryfast"),
        )

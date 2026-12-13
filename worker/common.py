"""共用：AWS 用戶端、S3 路徑、DynamoDB 狀態更新、S3 事件解析。

S3 路徑、DynamoDB 欄位、SQS 訊息都依照 docs/contracts.md（第 3、4、5 節）。
"""

import contextlib
import datetime
import json
import logging
import os
import re
import shutil
import tempfile
import urllib.parse
from concurrent.futures import ThreadPoolExecutor

import boto3
from boto3.s3.transfer import TransferConfig
from botocore.config import Config as BotoConfig
from botocore.exceptions import ClientError

log = logging.getLogger("cloudtube")

# ---------- 狀態（contracts.md 第 2 節） ----------
UPLOADING, SPLITTING, TRANSCODING, FINALIZING, READY, FAILED = (
    "UPLOADING",
    "SPLITTING",
    "TRANSCODING",
    "FINALIZING",
    "READY",
    "FAILED",
)

# ---------- S3 路徑（contracts.md 第 3 節） ----------
# video_id 依約定是 32 字元小寫 hex；開發測試時也接受英數、底線、連字號（例如 demo-0001）
UPLOAD_KEY_RE = re.compile(r"^uploads/([A-Za-z0-9_\-]{1,128})/source$")


def upload_key(vid):
    return f"uploads/{vid}/source"


def chunk_key(vid, idx):
    return f"chunks/{vid}/{idx:04d}.mp4"


def hls_key(vid, *parts):
    return "/".join(["videos", vid, *parts])


def chunk_playlist_key(vid, rend, idx):
    return hls_key(vid, rend, f"c{idx:04d}.m3u8")


CONTENT_TYPES = {
    ".m3u8": ("application/vnd.apple.mpegurl", "public, max-age=300"),
    ".ts": ("video/mp2t", "public, max-age=31536000, immutable"),
    ".jpg": ("image/jpeg", "public, max-age=86400"),
    ".mp4": ("video/mp4", None),
}


def now_iso():
    """UTC，ISO 8601，例如 2026-12-07T08:30:00Z（contracts.md 第 1 節）。"""
    return datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(text):
    try:
        return datetime.datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None


# ---------- 訊息解析 ----------


def parse_s3_event(body):
    """切割佇列的訊息 -> [(bucket, key)]。S3 設定通知時送的 TestEvent 回傳空串列。"""
    data = json.loads(body)
    if data.get("Event") == "s3:TestEvent":
        return []
    out = []
    for rec in data.get("Records", []):
        if not rec.get("eventName", "").startswith("ObjectCreated"):
            continue
        s3 = rec["s3"]
        # key 經過 URL 編碼（空白變 +），一定要先解碼
        out.append((s3["bucket"]["name"], urllib.parse.unquote_plus(s3["object"]["key"])))
    return out


def video_id_from_upload_key(key):
    m = UPLOAD_KEY_RE.match(key)
    return m.group(1) if m else None


def video_ids_of_message(kind, body):
    """失敗處理用：從訊息找出影片 ID（split 或 transcode 佇列都可）。"""
    try:
        if kind == "transcode":
            return [json.loads(body)["video_id"]]
        return [v for v in (video_id_from_upload_key(k) for _, k in parse_s3_event(body)) if v]
    except (ValueError, KeyError, TypeError):
        return []


# ---------- AWS ----------


class NullMetrics:
    def put(self, *args, **kwargs):
        pass


class Context:
    """包住設定與 AWS 用戶端，方便測試時替換。"""

    def __init__(self, cfg, session=None, metrics=None):
        self.cfg = cfg
        session = session or boto3.session.Session(region_name=cfg.region)
        bc = BotoConfig(retries={"max_attempts": 10, "mode": "adaptive"}, max_pool_connections=32)
        self.s3 = session.client("s3", config=bc)
        self.sqs = session.client("sqs", config=bc)
        self.table = session.resource("dynamodb", config=bc).Table(cfg.table)
        self.metrics = metrics or NullMetrics()

    # --- S3 ---
    def download(self, bucket, key, path):
        self.s3.download_file(bucket, key, path)

    def upload(self, path, bucket, key, threads=True):
        extra = {}
        ctype, cache = CONTENT_TYPES.get(os.path.splitext(path)[1].lower(), (None, None))
        if ctype:
            extra["ContentType"] = ctype
        if cache:
            extra["CacheControl"] = cache
        config = None if threads else TransferConfig(use_threads=False)
        self.s3.upload_file(path, bucket, key, ExtraArgs=extra or None, Config=config)

    def upload_many(self, pairs, bucket, workers=8):
        """pairs：[(本機路徑, key)]，平行上傳（每個檔案各用一條連線，避免連線池爆掉）。"""
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for f in [pool.submit(self.upload, p, bucket, k, False) for p, k in pairs]:
                f.result()

    def put_text(self, bucket, key, text):
        ctype, cache = CONTENT_TYPES.get(os.path.splitext(key)[1].lower(), ("text/plain", None))
        extra = {"CacheControl": cache} if cache else {}
        self.s3.put_object(Bucket=bucket, Key=key, Body=text.encode(), ContentType=ctype, **extra)

    def get_text(self, bucket, key):
        return self.s3.get_object(Bucket=bucket, Key=key)["Body"].read().decode()

    def free_bytes(self):
        """TMP_ROOT 所在磁碟（或 tmpfs）的剩餘空間。"""
        os.makedirs(self.cfg.tmp_root, exist_ok=True)
        return shutil.disk_usage(self.cfg.tmp_root).free

    @contextlib.contextmanager
    def workdir(self, name):
        os.makedirs(self.cfg.tmp_root, exist_ok=True)
        path = tempfile.mkdtemp(prefix=f"{name}-", dir=self.cfg.tmp_root)
        try:
            yield path
        finally:
            shutil.rmtree(path, ignore_errors=True)

    # --- DynamoDB（contracts.md 第 4 節） ---
    def get_video(self, vid):
        return self.table.get_item(Key={"video_id": vid}, ConsistentRead=True).get("Item")

    def mark_failed(self, vid, message):
        """標記失敗，原因寫進 error。影片已被刪除（項目不存在）或已經 READY 就不動。"""
        try:
            self.table.update_item(
                Key={"video_id": vid},
                UpdateExpression="SET #s = :failed, #e = :m, failed_at = :t",
                ConditionExpression="attribute_exists(video_id) AND #s <> :ready",
                ExpressionAttributeNames={"#s": "status", "#e": "error"},
                ExpressionAttributeValues={
                    ":failed": FAILED,
                    ":ready": READY,
                    ":m": message[:500],
                    ":t": now_iso(),
                },
            )
            self.metrics.put("VideosFailed", 1)
            log.warning("video %s marked FAILED: %s", vid, message[:200])
            return True
        except ClientError as e:
            if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
                return False
            raise


def is_conditional_failure(err):
    return (
        isinstance(err, ClientError)
        and err.response["Error"]["Code"] == "ConditionalCheckFailedException"
    )

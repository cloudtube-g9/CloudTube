"""端到端測試：用 moto 模擬 S3 / SQS / DynamoDB，真的跑 ffmpeg。"""

import dataclasses
import json
import os
import shutil
import subprocess

import boto3
import dlq_sweeper
import pytest
from common import Context
from config import Config
from moto import mock_aws
from worker_main import Worker

RAW, HLS, TABLE = "raw-b", "hls-b", "videos"

pytestmark = pytest.mark.skipif(
    not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="需要 ffmpeg / ffprobe"
)


def make_video(path, extra_in=(), extra_out=(), size="1280x720", seconds=12):
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"testsrc2=size={size}:rate=25",
            "-f",
            "lavfi",
            "-i",
            "sine=f=440:sample_rate=48000",
            "-t",
            str(seconds),
            *extra_in,
            "-g",
            "25",
            *extra_out,
            path,
        ],
        check=True,
    )


@pytest.fixture
def env(tmp_path):
    with mock_aws():
        s = boto3.session.Session(region_name="us-east-1")
        s3, sqs, ddb = s.client("s3"), s.client("sqs"), s.client("dynamodb")
        for b in (RAW, HLS):
            s3.create_bucket(Bucket=b)
        urls = {}
        for name in ("split", "transcode"):
            dlq = sqs.create_queue(QueueName=f"{name}-dlq")["QueueUrl"]
            arn = sqs.get_queue_attributes(QueueUrl=dlq, AttributeNames=["QueueArn"])["Attributes"][
                "QueueArn"
            ]
            q = sqs.create_queue(
                QueueName=name,
                Attributes={
                    "VisibilityTimeout": "600",
                    "RedrivePolicy": json.dumps(
                        {"deadLetterTargetArn": arn, "maxReceiveCount": "3"}
                    ),
                },
            )["QueueUrl"]
            urls[name], urls[name + "_dlq"] = q, dlq
        ddb.create_table(
            TableName=TABLE,
            BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[{"AttributeName": "video_id", "AttributeType": "S"}],
            KeySchema=[{"AttributeName": "video_id", "KeyType": "HASH"}],
        )
        cfg = Config(
            region="us-east-1",
            raw_bucket=RAW,
            hls_bucket=HLS,
            table=TABLE,
            split_queue_url=urls["split"],
            transcode_queue_url=urls["transcode"],
            split_dlq_url=urls["split_dlq"],
            transcode_dlq_url=urls["transcode_dlq"],
            chunk_seconds=4,
            retry_delay_seconds=0,
            heartbeat_seconds=1,
            heartbeat_extend_to=600,
            tmp_root=str(tmp_path / "work"),
            enable_metrics=False,
            enable_scale_in_protection=False,
            x264_preset="ultrafast",
        )
        ctx = Context(cfg, session=s)
        yield ctx, Worker(ctx), s3, sqs, tmp_path


def create_item(ctx, vid):
    """模擬 Web（contracts.md 第 4 節）：上傳前先建立 UPLOADING 項目。"""
    ctx.table.put_item(
        Item={
            "video_id": vid,
            "title": vid,
            "owner_sub": "u-1",
            "size_bytes": 1,
            "created_at": "2026-12-07T08:30:00Z",
            "status": "UPLOADING",
            "views": 0,
        }
    )


def upload_and_notify(ctx, s3, sqs, local, vid, create=True):
    if create:
        create_item(ctx, vid)
    key = f"uploads/{vid}/source"
    s3.upload_file(local, RAW, key)
    body = {
        "Records": [
            {
                "eventName": "ObjectCreated:Put",
                "s3": {"bucket": {"name": RAW}, "object": {"key": key}},
            }
        ]
    }
    sqs.send_message(QueueUrl=ctx.cfg.split_queue_url, MessageBody=json.dumps(body))


def drain(worker, limit=100):
    n, idle = 0, 0
    while idle < 2 and n < limit:
        if worker.poll_once(chunk_wait=0):
            n, idle = n + 1, 0
        else:
            idle += 1
    return n


def download_hls(s3, vid, dest):
    keys = [o["Key"] for o in s3.list_objects_v2(Bucket=HLS, Prefix=f"videos/{vid}/")["Contents"]]
    for k in keys:
        p = os.path.join(dest, os.path.relpath(k, f"videos/{vid}"))
        os.makedirs(os.path.dirname(p), exist_ok=True)
        s3.download_file(HLS, k, p)
    return keys


def probe(path, entries, stream="v:0"):
    return subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            stream,
            "-show_entries",
            entries,
            "-of",
            "default=nw=1:nk=1",
            path,
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split()


def test_happy_path_with_test_event_and_duplicate(env):
    ctx, worker, s3, sqs, tmp = env
    sqs.send_message(
        QueueUrl=ctx.cfg.split_queue_url,
        MessageBody=json.dumps({"Service": "Amazon S3", "Event": "s3:TestEvent"}),
    )
    src = str(tmp / "src.mp4")
    make_video(src)
    upload_and_notify(ctx, s3, sqs, src, "vid-1")

    assert worker.poll_once(chunk_wait=0)  # TestEvent，略過並刪除
    assert worker.poll_once(chunk_wait=0)  # 切割
    item = ctx.get_video("vid-1")
    assert item["status"] == "TRANSCODING" and int(item["total_chunks"]) >= 3
    assert list(item["renditions"]) == ["360p", "720p"]

    # 模擬 SQS 重複送達：把第 0 段的任務再送一次
    sqs.send_message(
        QueueUrl=ctx.cfg.transcode_queue_url,
        MessageBody=json.dumps(
            {
                "video_id": "vid-1",
                "idx": 0,
                "total_chunks": int(item["total_chunks"]),
                "chunk_key": "chunks/vid-1/0000.mp4",
            }
        ),
    )
    drain(worker)

    item = ctx.get_video("vid-1")
    total = int(item["total_chunks"])
    assert item["status"] == "READY"
    assert sorted(int(i) for i in item["done_chunks"]) == list(range(total))
    assert item["hls_master_key"] == "videos/vid-1/master.m3u8"
    assert item["thumbnail_key"] == "videos/vid-1/thumb.jpg"
    assert item["title"] == "vid-1" and item["views"] == 0  # Web 的欄位沒被動到
    # 段落檔名依 contracts.md 第 3 節
    raw_keys = [
        o["Key"] for o in s3.list_objects_v2(Bucket=RAW, Prefix="chunks/vid-1/")["Contents"]
    ]
    assert raw_keys[:2] == ["chunks/vid-1/0000.mp4", "chunks/vid-1/0001.mp4"]

    out = tmp / "hls"
    keys = download_hls(s3, "vid-1", str(out))
    assert "videos/vid-1/thumb.jpg" in keys
    assert "videos/vid-1/720p/c0000.m3u8" in keys and "videos/vid-1/720p/c0000_000.ts" in keys
    master = (out / "master.m3u8").read_text()
    assert "RESOLUTION=1280x720" in master and "RESOLUTION=640x360" in master
    assert 'URI="audio/index.m3u8"' in master
    audio_index = (out / "audio" / "index.m3u8").read_text()
    for line in audio_index.splitlines():
        if line.endswith(".ts"):
            assert (out / "audio" / line).exists(), line
    audio_dur = float(probe(str(out / "audio" / "index.m3u8"), "format=duration", stream="a")[0])
    assert abs(audio_dur - 12) < 0.3
    for rend in ("360p", "720p"):
        index = (out / rend / "index.m3u8").read_text()
        assert "#EXT-X-DISCONTINUITY" not in index
        first_ts = next(ln for ln in index.splitlines() if ln.endswith(".ts"))
        assert (
            probe(str(out / rend / first_ts), "stream=codec_type", stream="a") == []
        )  # 分段只有影像
        assert_continuous(out / rend, index)
        for line in index.splitlines():  # 播放清單引用的片段都存在
            if line.endswith(".ts"):
                assert (out / rend / line).exists(), line
        dur = float(probe(str(out / rend / "index.m3u8"), "format=duration", stream="v")[0])
        assert abs(dur - 12) < 0.5

    # 佇列都清空
    for url in (ctx.cfg.split_queue_url, ctx.cfg.transcode_queue_url):
        attrs = sqs.get_queue_attributes(QueueUrl=url, AttributeNames=["All"])["Attributes"]
        assert attrs["ApproximateNumberOfMessages"] == "0"
        assert attrs["ApproximateNumberOfMessagesNotVisible"] == "0"


def packets(path, entry):
    return sorted(
        float(x.strip(","))
        for x in probe(str(path), f"packet={entry}", stream="v:0")
        if x.strip(",") not in ("", "N/A")
    )


def assert_continuous(rdir, index):
    """段落交界處：下一段的第一格剛好接在上一段最後一格之後（PTS、DTS 都差一格）。"""
    names = [ln for ln in index.splitlines() if ln.endswith(".ts")]
    for prev, nxt in zip(names, names[1:], strict=False):
        if prev.split("_")[0] == nxt.split("_")[0]:  # 同一段內的片段，不是段落交界
            continue
        p_pts, n_pts = packets(rdir / prev, "pts_time"), packets(rdir / nxt, "pts_time")
        p_dts, n_dts = packets(rdir / prev, "dts_time"), packets(rdir / nxt, "dts_time")
        frame = p_pts[-1] - p_pts[-2]
        assert abs((n_pts[0] - p_pts[-1]) - frame) < 0.002, (prev, nxt, p_pts[-1], n_pts[0])
        assert abs((n_dts[0] - p_dts[-1]) - frame) < 0.002, (prev, nxt, p_dts[-1], n_dts[0])


def test_corrupt_file_goes_to_dlq_and_marked_failed(env):
    ctx, worker, s3, sqs, tmp = env
    bad = tmp / "bad.mp4"
    bad.write_text("test\n")
    upload_and_notify(ctx, s3, sqs, str(bad), "bad-1")

    for attempt in range(3):
        assert worker.poll_once(chunk_wait=0)
        status = ctx.get_video("bad-1")["status"]
        assert status == ("FAILED" if attempt == 2 else "SPLITTING")
    assert not worker.poll_once(chunk_wait=0)  # 第 4 次領取時 SQS 已移到 DLQ
    assert "error" in ctx.get_video("bad-1")
    # DLQ 清掃：看得到訊息，而且不刪除
    assert dlq_sweeper.sweep_once(ctx) == 1
    attrs = sqs.get_queue_attributes(
        QueueUrl=ctx.cfg.split_dlq_url, AttributeNames=["ApproximateNumberOfMessagesNotVisible"]
    )
    assert attrs["Attributes"]["ApproximateNumberOfMessagesNotVisible"] == "1"


def test_missing_object_crash_case_marked_by_sweeper(env):
    """模擬 Worker 整台掛掉：訊息直接被丟進 DLQ，沒有任何程式標記失敗 -> 由清掃標記。"""
    ctx, worker, s3, sqs, tmp = env
    create_item(ctx, "lost-1")
    body = {
        "Records": [
            {
                "eventName": "ObjectCreated:Put",
                "s3": {"bucket": {"name": RAW}, "object": {"key": "uploads/lost-1/source"}},
            }
        ]
    }
    sqs.send_message(QueueUrl=ctx.cfg.split_dlq_url, MessageBody=json.dumps(body))
    assert dlq_sweeper.sweep_once(ctx) == 1
    assert ctx.get_video("lost-1")["status"] == "FAILED"


def test_iphone_style_portrait_hevc_10bit_mov(env):
    ctx, worker, s3, sqs, tmp = env
    raw = str(tmp / "raw.mov")
    make_video(
        raw,
        size="1920x1080",
        seconds=8,
        extra_out=[
            "-c:v",
            "libx265",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p10le",
            "-tag:v",
            "hvc1",
            "-x265-params",
            "log-level=error",
            "-c:a",
            "aac",
        ],
    )
    rotated = str(tmp / "iphone.mov")
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-display_rotation",
            "90",
            "-i",
            raw,
            "-c",
            "copy",
            rotated,
        ],
        check=True,
    )
    upload_and_notify(ctx, s3, sqs, rotated, "iph-1")
    drain(worker)

    item = ctx.get_video("iph-1")
    assert item["status"] == "READY", item.get("error")
    assert (int(item["width"]), int(item["height"])) == (1080, 1920)
    out = tmp / "hls"
    download_hls(s3, "iph-1", str(out))
    assert "RESOLUTION=1080x1920" in (out / "master.m3u8").read_text()
    first = sorted((out / "1080p").glob("*.ts"))[0]
    assert probe(str(first), "stream=width,height,pix_fmt")[:3] == ["1080", "1920", "yuv420p"]


def test_video_without_audio(env):
    ctx, worker, s3, sqs, tmp = env
    src = str(tmp / "silent.mp4")
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=640x360:rate=25",
            "-t",
            "9",
            "-g",
            "25",
            src,
        ],
        check=True,
    )
    upload_and_notify(ctx, s3, sqs, src, "silent-1")
    drain(worker)
    item = ctx.get_video("silent-1")
    assert item["status"] == "READY", item.get("error")
    assert item["has_audio"] is False
    out = tmp / "hls"
    keys = download_hls(s3, "silent-1", str(out))
    assert not any("/audio/" in k for k in keys)
    master = (out / "master.m3u8").read_text()
    assert "EXT-X-MEDIA" not in master and 'CODECS="avc1.64001e"' in master


def test_upload_without_item_is_skipped(env):
    """Worker 不建立項目：DynamoDB 沒有這部影片就略過，訊息刪掉、不重試。"""
    ctx, worker, s3, sqs, tmp = env
    src = str(tmp / "src.mp4")
    make_video(src, seconds=3)
    upload_and_notify(ctx, s3, sqs, src, "ghost-1", create=False)
    assert worker.poll_once(chunk_wait=0)
    assert ctx.get_video("ghost-1") is None
    assert not worker.poll_once(chunk_wait=0)
    assert "Contents" not in s3.list_objects_v2(Bucket=RAW, Prefix="chunks/ghost-1/")


def test_video_deleted_during_transcode(env):
    """切割完成後影片被刪除：剩下的分段任務直接刪掉，不寫回 DynamoDB。"""
    ctx, worker, s3, sqs, tmp = env
    src = str(tmp / "src.mp4")
    make_video(src)
    upload_and_notify(ctx, s3, sqs, src, "del-1")
    assert worker.poll_once(chunk_wait=0)  # 切割
    ctx.table.delete_item(Key={"video_id": "del-1"})
    drain(worker)
    assert ctx.get_video("del-1") is None
    attrs = sqs.get_queue_attributes(QueueUrl=ctx.cfg.transcode_queue_url, AttributeNames=["All"])[
        "Attributes"
    ]
    assert attrs["ApproximateNumberOfMessages"] == "0"
    assert attrs["ApproximateNumberOfMessagesNotVisible"] == "0"


def test_dlq_urls_found_from_redrive_policy(env):
    """正式環境的 /etc/cloudtube.env 沒有 DLQ 變數：從主佇列的 RedrivePolicy 找到 DLQ。"""
    ctx, worker, s3, sqs, tmp = env
    dlqs = {"split": ctx.cfg.split_dlq_url, "transcode": ctx.cfg.transcode_dlq_url}
    ctx.cfg = dataclasses.replace(ctx.cfg, split_dlq_url="", transcode_dlq_url="")
    assert dict(dlq_sweeper.resolve_dlq_urls(ctx)) == dlqs

    create_item(ctx, "lost-2")
    sqs.send_message(
        QueueUrl=dlqs["transcode"],
        MessageBody=json.dumps(
            {
                "video_id": "lost-2",
                "idx": 0,
                "total_chunks": 1,
                "chunk_key": "chunks/lost-2/0000.mp4",
            }
        ),
    )
    assert dlq_sweeper.sweep_once(ctx) == 1
    assert ctx.get_video("lost-2")["status"] == "FAILED"


def test_queue_without_redrive_policy_is_skipped(env):
    ctx, worker, s3, sqs, tmp = env
    plain = sqs.create_queue(QueueName="no-redrive")["QueueUrl"]
    ctx.cfg = dataclasses.replace(
        ctx.cfg, split_dlq_url="", transcode_dlq_url="", split_queue_url=plain
    )
    assert [k for k, _ in dlq_sweeper.resolve_dlq_urls(ctx)] == ["transcode"]


def test_not_enough_temp_space_fails_with_clear_error(env, monkeypatch):
    """暫存空間不夠：不下載、不跑 ffmpeg，重試 3 次後標記 FAILED，error 說明原因。"""
    ctx, worker, s3, sqs, tmp = env
    src = str(tmp / "src.mp4")
    make_video(src, seconds=3)
    monkeypatch.setattr(ctx, "free_bytes", lambda: 100 * 1024**2)  # 只剩 100 MB
    upload_and_notify(ctx, s3, sqs, src, "full-1")
    for _ in range(3):
        assert worker.poll_once(chunk_wait=0)
    item = ctx.get_video("full-1")
    assert item["status"] == "FAILED"
    assert "暫存空間不足" in item["error"] and "TMP_ROOT=" in item["error"]


def test_unwritable_tmp_root_stops_worker_before_taking_tasks(env):
    """暫存資料夾寫不進去：啟動時就結束，不領任務（不會把影片送進 DLQ）。"""
    ctx, worker, s3, sqs, tmp = env
    blocker = tmp / "not-a-dir"
    blocker.write_text("x")
    ctx.cfg = dataclasses.replace(ctx.cfg, tmp_root=str(blocker / "cloudtube"))
    with pytest.raises(SystemExit, match="無法寫入"):
        worker.run_forever()

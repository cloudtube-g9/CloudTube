import json

import ffmpeg_cmd as ff
import pytest
from common import (
    chunk_key,
    chunk_playlist_key,
    hls_key,
    parse_s3_event,
    video_id_from_upload_key,
    video_ids_of_message,
)
from playlist import build_master, merge_chunk_playlists


def test_renditions_by_short_side():
    assert ff.choose_renditions(1920, 1080) == ["360p", "720p", "1080p"]
    assert ff.choose_renditions(1080, 1920) == ["360p", "720p", "1080p"]  # 直拍
    assert ff.choose_renditions(1280, 720) == ["360p", "720p"]
    assert ff.choose_renditions(320, 240) == ["360p"]


def test_output_resolution():
    assert ff.output_resolution(1920, 1080, "720p") == "1280x720"
    assert ff.output_resolution(1080, 1920, "360p") == "360x640"


def test_parse_probe_rotation_and_audio():
    data = {
        "format": {"duration": "12.5"},
        "streams": [
            {
                "codec_type": "video",
                "width": 1920,
                "height": 1080,
                "side_data_list": [{"rotation": -90}],
            },
            {"codec_type": "audio"},
        ],
    }
    assert ff.parse_probe(json.dumps(data)) == {
        "duration": 12.5,
        "width": 1080,
        "height": 1920,
        "has_audio": True,
    }


def test_parse_probe_rejects_non_video():
    with pytest.raises(ff.FFmpegError):
        ff.parse_probe({"format": {"duration": "3"}, "streams": [{"codec_type": "audio"}]})


def test_parse_segment_csv():
    rows = ff.parse_segment_csv("0001.mp4,40.0,80.0\n0000.mp4,0.0,40.0\n")
    assert rows == [(0, "0000.mp4", 0.0, 40.0), (1, "0001.mp4", 40.0, 40.0)]
    with pytest.raises(ff.FFmpegError):
        ff.parse_segment_csv("0000.mp4,0,1\n0002.mp4,2,3\n")


def test_transcode_cmd_video_only_copyts():
    cmd = ff.transcode_cmd("in.mkv", ["360p", "720p"], "/tmp/x", 3, duration=30.5)
    line = " ".join(cmd)
    assert "split=2" in line and "format=yuv420p" in line
    assert cmd.index("-copyts") < cmd.index("-i")  # -copyts 是輸入選項
    assert "-output_ts_offset" not in line
    assert line.count("-an") == 2 and "aac" not in line  # 聲音不在分段裡轉
    assert line.count("-sc_threshold 0") == 2
    assert "lt(t,28.500)" in line
    assert "c0003_%03d.ts" in line and "c0003.m3u8" in line


def test_split_keeps_original_timestamps_and_video_only():
    line = " ".join(ff.split_cmd("in.mp4", "/tmp/c", 120, "/tmp/c.csv"))
    assert "-reset_timestamps" not in line
    assert "0:a" not in line and "-c copy" in line
    assert line.endswith("/tmp/c/%04d.mp4")


def test_audio_cmd():
    cmd = ff.audio_cmd("in.mp4", "/tmp/a")
    assert cmd.index("-copyts") < cmd.index("-i")
    assert "0:a:0" in cmd and "-vn" in cmd and "a_%04d.ts" in " ".join(cmd)


def test_s3_event_parsing():
    assert parse_s3_event(json.dumps({"Service": "Amazon S3", "Event": "s3:TestEvent"})) == []
    body = json.dumps(
        {
            "Records": [
                {
                    "eventName": "ObjectCreated:Put",
                    "s3": {
                        "bucket": {"name": "b"},
                        "object": {"key": "uploads/abc-1/source", "size": 1},
                    },
                }
            ]
        }
    )
    assert parse_s3_event(body) == [("b", "uploads/abc-1/source")]
    assert video_id_from_upload_key("uploads/abc-1/source") == "abc-1"
    assert video_id_from_upload_key("uploads/abc/source.mp4") is None
    assert video_id_from_upload_key("raw/abc/source") is None
    assert video_ids_of_message("split", body) == ["abc-1"]
    assert video_ids_of_message("transcode", json.dumps({"video_id": "v9"})) == ["v9"]
    assert video_ids_of_message("transcode", "not json") == []


def test_url_encoded_key():
    body = json.dumps(
        {
            "Records": [
                {
                    "eventName": "ObjectCreated:Put",
                    "s3": {"bucket": {"name": "b"}, "object": {"key": "uploads/a%2Bb/source+x"}},
                }
            ]
        }
    )
    assert parse_s3_event(body) == [("b", "uploads/a+b/source x")]


def test_merge_playlists():
    a = "#EXTM3U\n#EXTINF:6.0,\nc00000_000.ts\n#EXTINF:4.2,\nc00000_001.ts\n#EXT-X-ENDLIST\n"
    b = "#EXTM3U\n#EXTINF:6.4,\nc00001_000.ts\n#EXT-X-ENDLIST\n"
    out = merge_chunk_playlists([a, b])
    assert "#EXT-X-TARGETDURATION:7" in out
    assert "#EXT-X-DISCONTINUITY" not in out  # 時間戳連續，不需要
    assert out.index("c00000_001.ts") < out.index("c00001_000.ts")
    assert out.rstrip().endswith("#EXT-X-ENDLIST")


def test_master_with_audio_group():
    m = build_master(["360p", "720p"], {"360p": "640x360", "720p": "1280x720"}, has_audio=True)
    assert '#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="aud"' in m and 'URI="audio/index.m3u8"' in m
    assert m.count('AUDIO="aud"') == 2
    assert 'CODECS="avc1.64001f,mp4a.40.2"' in m


def test_master_without_audio():
    m = build_master(["360p"], {"360p": "640x360"}, has_audio=False)
    assert 'RESOLUTION=640x360,CODECS="avc1.64001e"' in m
    assert "EXT-X-MEDIA" not in m and "AUDIO=" not in m


def test_keyframe_expr_skips_tail():
    assert ff.keyframe_expr() == "expr:gte(t,n_forced*6)"
    assert ff.keyframe_expr(30.5) == "expr:gte(t,n_forced*6)*lt(t,28.500)"
    assert ff.keyframe_expr(1.0) == "expr:gte(t,n_forced*6)"


def test_contract_paths():
    """contracts.md 第 3 節的路徑。"""
    vid = "0123456789abcdef0123456789abcdef"
    assert chunk_key(vid, 7) == f"chunks/{vid}/0007.mp4"
    assert hls_key(vid, "master.m3u8") == f"videos/{vid}/master.m3u8"
    assert chunk_playlist_key(vid, "720p", 7) == f"videos/{vid}/720p/c0007.m3u8"
    assert video_id_from_upload_key(f"uploads/{vid}/source") == vid


def test_space_needed():
    from split import space_needed

    gb = 1024**3
    assert space_needed(5 * gb) == 10 * gb + 256 * 1024**2  # 5 GB 影片要約 10.25 GB

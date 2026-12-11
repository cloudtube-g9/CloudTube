from unittest.mock import patch

import pytest

from web.config import Config
from web.services.s3_service import (
    delete_prefix,
    delete_video_files,
)


@patch("web.services.s3_service.get_s3_client")
def test_delete_prefix_pagination(mock_client):
    s3 = mock_client.return_value
    paginator = s3.get_paginator.return_value

    paginator.paginate.return_value = [
        {
            "Contents": [
                {"Key": "videos/video1/master.m3u8"},
                {"Key": "videos/video1/thumb.jpg"},
            ]
        },
        {"Contents": [{"Key": "videos/video1/360p/index.m3u8"}]},
    ]

    s3.delete_objects.return_value = {}

    delete_prefix("test-bucket", "videos/video1/")

    s3.get_paginator.assert_called_once_with("list_objects_v2")

    paginator.paginate.assert_called_once_with(
        Bucket="test-bucket",
        Prefix="videos/video1/",
    )

    assert s3.delete_objects.call_count == 2

    first_call = s3.delete_objects.call_args_list[0].kwargs

    assert first_call["Delete"]["Objects"] == [
        {"Key": "videos/video1/master.m3u8"},
        {"Key": "videos/video1/thumb.jpg"},
    ]


@patch("web.services.s3_service.get_s3_client")
def test_delete_empty_prefix(mock_client):
    s3 = mock_client.return_value
    paginator = s3.get_paginator.return_value

    paginator.paginate.return_value = [{}]

    delete_prefix("test-bucket", "videos/video1/")

    s3.delete_objects.assert_not_called()


@patch("web.services.s3_service.get_s3_client")
def test_delete_prefix_failure(mock_client):
    s3 = mock_client.return_value
    paginator = s3.get_paginator.return_value

    paginator.paginate.return_value = [{"Contents": [{"Key": "videos/video1/master.m3u8"}]}]

    s3.delete_objects.return_value = {
        "Errors": [
            {
                "Key": "videos/video1/master.m3u8",
                "Code": "AccessDenied",
            }
        ]
    }

    with pytest.raises(RuntimeError):
        delete_prefix("test-bucket", "videos/video1/")


@patch("web.services.s3_service.delete_prefix")
def test_delete_video_files(mock_delete, monkeypatch):
    monkeypatch.setattr(Config, "RAW_BUCKET", "test-raw")

    monkeypatch.setattr(Config, "HLS_BUCKET", "test-hls")

    delete_video_files("video1")

    calls = [call.args for call in mock_delete.call_args_list]

    assert calls == [
        ("test-raw", "uploads/video1/"),
        ("test-raw", "chunks/video1/"),
        ("test-hls", "videos/video1/"),
    ]

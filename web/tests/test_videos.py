from decimal import Decimal
from unittest.mock import patch

import pytest

from web.app import app


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setitem(app.config, "TESTING", True)

    with app.test_client() as client:
        yield client


@patch("web.app.list_ready_videos")
def test_list_videos(mock_list, client):
    mock_list.return_value = [
        {
            "video_id": "test123",
            "title": "Test Video",
            "duration_sec": Decimal("120.5"),
            "views": Decimal("10"),
            "created_at": "2026-12-11T08:00:00Z",
            "status": "READY",
        }
    ]

    response = client.get("/api/videos")

    assert response.status_code == 200

    videos = response.get_json()["videos"]

    assert len(videos) == 1
    assert videos[0]["title"] == "Test Video"
    assert videos[0]["views"] == 10
    assert videos[0]["duration_sec"] == 120.5
    assert videos[0]["thumbnail_url"] == "/videos/test123/thumb.jpg"
    assert videos[0]["playlist_url"] == "/videos/test123/master.m3u8"


@patch("web.app.list_ready_videos")
def test_empty_video_list(mock_list, client):
    mock_list.return_value = []

    response = client.get("/api/videos")

    assert response.status_code == 200
    assert response.get_json() == {"videos": []}


@patch("web.app.get_video")
def test_video_transcoding(mock_get, client):
    mock_get.return_value = {
        "video_id": "test123",
        "status": "TRANSCODING",
        "total_chunks": Decimal("10"),
        "done_chunks": {0, 1, 2, 3},
    }

    response = client.get("/api/videos/test123")

    assert response.status_code == 200
    assert response.get_json() == {
        "video_id": "test123",
        "status": "TRANSCODING",
        "done": 4,
        "total": 10,
        "error": None,
    }


@patch("web.app.get_video")
def test_video_uploading(mock_get, client):
    mock_get.return_value = {
        "video_id": "test123",
        "status": "UPLOADING",
    }

    response = client.get("/api/videos/test123")

    assert response.status_code == 200

    data = response.get_json()

    assert data["done"] == 0
    assert data["total"] is None


@patch("web.app.get_video")
def test_video_ready(mock_get, client):
    mock_get.return_value = {
        "video_id": "test123",
        "status": "READY",
        "total_chunks": Decimal("3"),
        "done_chunks": {0, 1, 2},
    }

    response = client.get("/api/videos/test123")

    assert response.status_code == 200
    assert response.get_json()["status"] == "READY"


@patch("web.app.get_video")
def test_video_failed(mock_get, client):
    mock_get.return_value = {
        "video_id": "test123",
        "status": "FAILED",
        "error": "Transcoding failed",
    }

    response = client.get("/api/videos/test123")

    assert response.status_code == 200
    assert response.get_json()["error"] == "Transcoding failed"


@patch("web.app.get_video")
def test_video_not_found(mock_get, client):
    mock_get.return_value = None

    response = client.get("/api/videos/not-found")

    assert response.status_code == 404

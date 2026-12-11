from unittest.mock import patch

import pytest

from web.app import app


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setitem(app.config, "TESTING", True)

    with app.test_client() as client:
        yield client


@patch("web.app.get_video")
def test_watch_ready_video(mock_get, client):
    mock_get.return_value = {
        "video_id": "video1",
        "title": "HLS Test Video",
        "status": "READY",
        "views": 12,
        "duration_sec": 150,
    }

    response = client.get("/watch/video1")

    assert response.status_code == 200
    assert b"HLS Test Video" in response.data
    assert b"/videos/video1/master.m3u8" in response.data
    assert b"12 views" in response.data


@patch("web.app.get_video")
def test_watch_not_found(mock_get, client):
    mock_get.return_value = None

    response = client.get("/watch/video1")

    assert response.status_code == 404


@patch("web.app.get_video")
def test_watch_not_ready(mock_get, client):
    mock_get.return_value = {
        "video_id": "video1",
        "status": "TRANSCODING",
    }

    response = client.get("/watch/video1")

    assert response.status_code == 404


@patch("web.app.increment_views")
def test_record_view(mock_increment, client):
    mock_increment.return_value = True

    response = client.post("/api/videos/video1/view")

    assert response.status_code == 204

    mock_increment.assert_called_once_with("video1")


@patch("web.app.increment_views")
def test_record_view_not_available(mock_increment, client):
    mock_increment.return_value = False

    response = client.post("/api/videos/video1/view")

    assert response.status_code == 404


@patch("web.app.increment_views")
def test_record_view_failure(mock_increment, client):
    mock_increment.side_effect = RuntimeError("Database error")

    response = client.post("/api/videos/video1/view")

    assert response.status_code == 500

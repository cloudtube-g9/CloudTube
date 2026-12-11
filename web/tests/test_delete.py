import time
from unittest.mock import patch

import pytest

from web.app import app


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setitem(app.config, "TESTING", True)
    monkeypatch.setitem(app.config, "AUTH_DISABLED", False)
    monkeypatch.setitem(app.config, "SECRET_KEY", "test-secret-key")
    monkeypatch.setitem(app.config, "SESSION_COOKIE_SECURE", False)

    with app.test_client() as client:
        yield client


def login_as(client, sub):
    with client.session_transaction() as session:
        session["user"] = {
            "sub": sub,
            "username": "Test User",
            "expires_at": time.time() + 3600,
        }


@patch("web.app.get_video")
def test_delete_unauthorized(mock_get, client):
    response = client.delete("/api/videos/video1")

    assert response.status_code == 401

    mock_get.assert_not_called()


@patch("web.app.get_video")
def test_delete_not_found(mock_get, client):
    login_as(client, "user1")

    mock_get.return_value = None

    response = client.delete("/api/videos/video1")

    assert response.status_code == 404


@patch("web.app.delete_video_files")
@patch("web.app.get_video")
def test_delete_forbidden(mock_get, mock_files, client):
    login_as(client, "user1")

    mock_get.return_value = {
        "video_id": "video1",
        "owner_sub": "user2",
        "status": "READY",
    }

    response = client.delete("/api/videos/video1")

    assert response.status_code == 403

    mock_files.assert_not_called()


@patch("web.app.delete_video_files")
@patch("web.app.get_video")
def test_delete_processing_video(mock_get, mock_files, client):
    login_as(client, "user1")

    mock_get.return_value = {
        "video_id": "video1",
        "owner_sub": "user1",
        "status": "TRANSCODING",
    }

    response = client.delete("/api/videos/video1")

    assert response.status_code == 409

    mock_files.assert_not_called()


@patch("web.app.delete_video")
@patch("web.app.delete_video_files")
@patch("web.app.get_video")
def test_delete_success(mock_get, mock_files, mock_delete, client):
    login_as(client, "user1")

    mock_get.return_value = {
        "video_id": "video1",
        "owner_sub": "user1",
        "status": "READY",
    }

    mock_delete.return_value = True

    response = client.delete("/api/videos/video1")

    assert response.status_code == 204

    mock_files.assert_called_once_with("video1")
    mock_delete.assert_called_once_with("video1", "user1")


@patch("web.app.delete_video")
@patch("web.app.delete_video_files")
@patch("web.app.get_video")
def test_delete_s3_failure(mock_get, mock_files, mock_delete, client):
    login_as(client, "user1")

    mock_get.return_value = {
        "video_id": "video1",
        "owner_sub": "user1",
        "status": "READY",
    }

    mock_files.side_effect = RuntimeError("S3 error")

    response = client.delete("/api/videos/video1")

    assert response.status_code == 500

    mock_delete.assert_not_called()


@patch("web.app.delete_video")
@patch("web.app.delete_video_files")
@patch("web.app.get_video")
def test_delete_condition_failed(mock_get, mock_files, mock_delete, client):
    login_as(client, "user1")

    mock_get.return_value = {
        "video_id": "video1",
        "owner_sub": "user1",
        "status": "READY",
    }

    mock_delete.return_value = False

    response = client.delete("/api/videos/video1")

    assert response.status_code == 409


@pytest.mark.parametrize(
    ("user_sub", "expected"),
    [
        ("user1", True),
        ("user2", False),
        (None, False),
    ],
)
@patch("web.app.get_video")
def test_delete_button_visibility(mock_get, user_sub, expected, client):
    if user_sub is not None:
        login_as(client, user_sub)

    mock_get.return_value = {
        "video_id": "video1",
        "title": "Test Video",
        "owner_sub": "user1",
        "status": "READY",
        "views": 0,
        "duration_sec": 30,
    }

    response = client.get("/watch/video1")

    assert response.status_code == 200

    assert (b'id="delete-btn"' in response.data) == expected

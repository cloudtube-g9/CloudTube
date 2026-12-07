from unittest.mock import patch

import pytest

from web.app import app


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setitem(app.config, "TESTING", True)
    monkeypatch.setitem(app.config, "AUTH_DISABLED", True)

    with app.test_client() as client:
        yield client


@patch("web.app.create_video")
@patch("web.app.generate_upload_url")
def test_create_upload(mock_url, mock_create, client):
    mock_url.return_value = "https://example.com/upload"

    response = client.post(
        "/api/uploads",
        json={
            "title": "Test Video",
            "size_bytes": 10485760,
        },
    )

    assert response.status_code == 201

    data = response.get_json()

    assert len(data["video_id"]) == 32
    assert data["upload_url"] == "https://example.com/upload"

    mock_url.assert_called_once_with(data["video_id"])
    mock_create.assert_called_once_with(
        video_id=data["video_id"],
        title="Test Video",
        owner_sub="local-dev-user",
        size_bytes=10485760,
    )


def test_empty_title(client):
    response = client.post(
        "/api/uploads",
        json={
            "title": "",
            "size_bytes": 1024,
        },
    )

    assert response.status_code == 400


def test_invalid_size(client):
    response = client.post(
        "/api/uploads",
        json={
            "title": "Test Video",
            "size_bytes": -1,
        },
    )

    assert response.status_code == 400


def test_file_too_large(client):
    response = client.post(
        "/api/uploads",
        json={
            "title": "Test Video",
            "size_bytes": 6 * 1024**3,
        },
    )

    assert response.status_code == 400


def test_invalid_json(client):
    response = client.post("/api/uploads", json=["invalid"])

    assert response.status_code == 400


def test_authentication_required(client, monkeypatch):
    monkeypatch.setitem(app.config, "AUTH_DISABLED", False)

    response = client.post(
        "/api/uploads",
        json={
            "title": "Test Video",
            "size_bytes": 1024,
        },
    )

    assert response.status_code == 401

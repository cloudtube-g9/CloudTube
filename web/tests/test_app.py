from unittest.mock import patch

import pytest

from web.app import app


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setitem(app.config, "TESTING", True)

    with app.test_client() as client:
        yield client


def test_healthz(client):
    response = client.get("/healthz")

    assert response.status_code == 200
    assert response.get_json() == {"status": "ok"}


def test_index(client):
    response = client.get("/")

    assert response.status_code == 200


def test_upload(client, monkeypatch):
    monkeypatch.setitem(app.config, "AUTH_DISABLED", True)

    response = client.get("/upload")

    assert response.status_code == 200


@patch("web.app.get_video")
def test_watch(mock_get, client):
    mock_get.return_value = {
        "video_id": "video1",
        "title": "Test Video",
        "status": "READY",
        "views": 0,
        "duration_sec": 120,
    }

    response = client.get("/watch/video1")

    assert response.status_code == 200
    assert b"Test Video" in response.data

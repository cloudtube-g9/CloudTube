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


def test_upload(client):
    response = client.get("/upload")

    assert response.status_code == 200


def test_watch(client):
    response = client.get("/watch/video1")

    assert response.status_code == 200

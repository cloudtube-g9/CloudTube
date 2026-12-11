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


def test_upload_requires_login(client):
    response = client.get("/upload")

    assert response.status_code == 302
    assert response.headers["Location"] == "/login"


def test_authenticated_upload_page(client):
    with client.session_transaction() as session:
        session["user"] = {
            "sub": "test-user",
            "username": "Test User",
            "expires_at": time.time() + 3600,
        }

    response = client.get("/upload")

    assert response.status_code == 200


def test_upload_api_requires_login(client):
    response = client.post(
        "/api/uploads",
        json={
            "title": "Test Video",
            "size_bytes": 1024,
        },
    )

    assert response.status_code == 401


@patch("web.app.create_video")
@patch("web.app.generate_upload_url")
def test_upload_uses_authenticated_owner(mock_url, mock_create, client):
    mock_url.return_value = "https://example.com/upload"

    with client.session_transaction() as session:
        session["user"] = {
            "sub": "cognito-user-123",
            "username": "Test User",
            "expires_at": time.time() + 3600,
        }

    response = client.post(
        "/api/uploads",
        json={
            "title": "Test Video",
            "size_bytes": 1024,
        },
    )

    assert response.status_code == 201

    mock_create.assert_called_once()

    # 支援原本使用 positional 或 keyword arguments 的寫法
    args = mock_create.call_args.args
    kwargs = mock_create.call_args.kwargs

    owner = kwargs.get("owner_sub")

    if owner is None:
        owner = args[2]

    assert owner == "cognito-user-123"


@patch("web.app.create_login_request")
def test_login_redirect(mock_login, client):
    mock_login.return_value = (
        "https://example.com/oauth2/authorize",
        {
            "state": "test-state",
            "nonce": "test-nonce",
            "verifier": "test-verifier",
        },
    )

    response = client.get("/login")

    assert response.status_code == 302
    assert response.headers["Location"] == ("https://example.com/oauth2/authorize")

    with client.session_transaction() as session:
        assert session["oauth"]["state"] == "test-state"


def test_callback_without_state(client):
    response = client.get("/auth/callback?code=test")

    assert response.status_code == 400


def test_callback_invalid_state(client):
    with client.session_transaction() as session:
        session["oauth"] = {
            "state": "correct-state",
            "nonce": "test-nonce",
            "verifier": "test-verifier",
        }

    response = client.get("/auth/callback?code=test&state=wrong-state")

    assert response.status_code == 400


@patch("web.app.verify_id_token")
@patch("web.app.exchange_code")
def test_callback_success(mock_exchange, mock_verify, client):
    mock_exchange.return_value = {
        "id_token": "mock-token",
    }

    mock_verify.return_value = {
        "sub": "cognito-user-123",
        "cognito:username": "Test User",
        "exp": time.time() + 3600,
    }

    with client.session_transaction() as session:
        session["oauth"] = {
            "state": "test-state",
            "nonce": "test-nonce",
            "verifier": "test-verifier",
        }

    response = client.get("/auth/callback?code=test&state=test-state")

    assert response.status_code == 302

    mock_exchange.assert_called_once_with("test", "test-verifier")

    mock_verify.assert_called_once_with("mock-token", "test-nonce")

    with client.session_transaction() as session:
        assert session["user"]["sub"] == ("cognito-user-123")
        assert "oauth" not in session


@patch("web.app.get_logout_url")
def test_logout(mock_logout, client):
    mock_logout.return_value = "https://example.com/logout"

    with client.session_transaction() as session:
        session["user"] = {
            "sub": "test-user",
            "username": "Test User",
            "expires_at": time.time() + 3600,
        }

    response = client.get("/logout")

    assert response.status_code == 302

    with client.session_transaction() as session:
        assert "user" not in session


def test_expired_session(client):
    with client.session_transaction() as session:
        session["user"] = {
            "sub": "test-user",
            "username": "Test User",
            "expires_at": time.time() - 100,
        }

    response = client.get("/upload")

    assert response.status_code == 302

    with client.session_transaction() as session:
        assert "user" not in session

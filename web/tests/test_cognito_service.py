import base64
import hashlib
import time
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from web.app import app
from web.services.cognito_service import (
    create_login_request,
    exchange_code,
    get_logout_url,
    verify_id_token,
)


@pytest.fixture
def cognito_context(monkeypatch):
    settings = {
        "AWS_REGION": "us-east-1",
        "COGNITO_USER_POOL_ID": "us-east-1_TestPool",
        "COGNITO_CLIENT_ID": "test-client-id",
        "COGNITO_DOMAIN": "https://example.auth.us-east-1.amazoncognito.com",
        "APP_BASE_URL": "http://localhost:5000",
    }

    for key, value in settings.items():
        monkeypatch.setitem(app.config, key, value)

    with app.app_context():
        yield


@pytest.fixture
def private_key():
    return rsa.generate_private_key(
        public_exponent=65537,
        key_size=2048,
    )


def make_token(private_key, **overrides):
    now = int(time.time())

    claims = {
        "sub": "test-user",
        "iss": ("https://cognito-idp.us-east-1.amazonaws.com/us-east-1_TestPool"),
        "aud": "test-client-id",
        "iat": now,
        "exp": now + 3600,
        "token_use": "id",
        "nonce": "test-nonce",
    }

    claims.update(overrides)

    return jwt.encode(
        claims,
        private_key,
        algorithm="RS256",
    )


def test_login_request(cognito_context):
    url, oauth = create_login_request()

    params = parse_qs(urlparse(url).query)

    assert params["response_type"] == ["code"]
    assert params["client_id"] == ["test-client-id"]

    assert params["redirect_uri"] == ["http://localhost:5000/auth/callback"]

    assert params["state"] == [oauth["state"]]
    assert params["nonce"] == [oauth["nonce"]]
    assert params["code_challenge_method"] == ["S256"]

    digest = hashlib.sha256(oauth["verifier"].encode()).digest()

    expected = base64.urlsafe_b64encode(digest).decode().rstrip("=")

    assert params["code_challenge"] == [expected]


def test_login_request_randomness(cognito_context):
    _, first = create_login_request()
    _, second = create_login_request()

    assert first["state"] != second["state"]
    assert first["nonce"] != second["nonce"]
    assert first["verifier"] != second["verifier"]


@patch("web.services.cognito_service.requests.post")
def test_exchange_code(mock_post, cognito_context):
    mock_post.return_value.json.return_value = {
        "id_token": "test-token",
    }

    result = exchange_code(
        "test-code",
        "test-verifier",
    )

    assert result["id_token"] == "test-token"

    params = mock_post.call_args.kwargs["data"]

    assert params["grant_type"] == "authorization_code"
    assert params["code"] == "test-code"
    assert params["code_verifier"] == "test-verifier"
    assert params["client_id"] == "test-client-id"

    mock_post.return_value.raise_for_status.assert_called_once()


@patch("web.services.cognito_service.jwt.PyJWKClient")
def test_valid_id_token(
    mock_jwks,
    cognito_context,
    private_key,
):
    signing_key = mock_jwks.return_value.get_signing_key_from_jwt.return_value

    signing_key.key = private_key.public_key()

    token = make_token(private_key)

    claims = verify_id_token(token, "test-nonce")

    assert claims["sub"] == "test-user"


@pytest.mark.parametrize(
    ("overrides", "expected_error"),
    [
        (
            {"exp": 1},
            jwt.ExpiredSignatureError,
        ),
        (
            {"aud": "wrong-client"},
            jwt.InvalidAudienceError,
        ),
        (
            {"iss": "https://wrong-issuer.example.com"},
            jwt.InvalidIssuerError,
        ),
        (
            {"nonce": "wrong-nonce"},
            ValueError,
        ),
        (
            {"token_use": "access"},
            ValueError,
        ),
    ],
)
@patch("web.services.cognito_service.jwt.PyJWKClient")
def test_invalid_id_token(
    mock_jwks,
    overrides,
    expected_error,
    cognito_context,
    private_key,
):
    signing_key = mock_jwks.return_value.get_signing_key_from_jwt.return_value

    signing_key.key = private_key.public_key()

    token = make_token(private_key, **overrides)

    with pytest.raises(expected_error):
        verify_id_token(token, "test-nonce")


@patch("web.services.cognito_service.jwt.PyJWKClient")
def test_invalid_signature(
    mock_jwks,
    cognito_context,
    private_key,
):
    other_key = rsa.generate_private_key(
        public_exponent=65537,
        key_size=2048,
    )

    signing_key = mock_jwks.return_value.get_signing_key_from_jwt.return_value

    signing_key.key = other_key.public_key()

    token = make_token(private_key)

    with pytest.raises(jwt.InvalidSignatureError):
        verify_id_token(token, "test-nonce")


def test_logout_url(cognito_context):
    url = get_logout_url()

    params = parse_qs(urlparse(url).query)

    assert params["client_id"] == ["test-client-id"]
    assert params["logout_uri"] == ["http://localhost:5000/"]

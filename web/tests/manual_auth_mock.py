import secrets
import time
from unittest.mock import patch
from urllib.parse import urlencode

from flask import redirect, request, url_for

from web.app import app
from web.tests.manual_mock import (
    mock_get_video,
    mock_increment_views,
    mock_list_videos,
)

pending_codes = {}


def mock_create_login_request():
    state = secrets.token_urlsafe(32)
    nonce = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(64)

    params = {"state": state}

    return (
        f"/mock-cognito/login?{urlencode(params)}",
        {
            "state": state,
            "nonce": nonce,
            "verifier": verifier,
        },
    )


def mock_exchange_code(code, verifier):
    if not pending_codes.pop(code, False):
        raise ValueError("Invalid authorization code")

    return {"id_token": "mock-id-token"}


def mock_verify_id_token(token, nonce):
    if token != "mock-id-token":
        raise ValueError("Invalid token")

    return {
        "sub": "mock-cognito-user-001",
        "cognito:username": "Test User",
        "exp": int(time.time()) + 3600,
    }


@app.get("/mock-cognito/login")
def mock_cognito_login():
    state = request.args.get("state", "")
    code = secrets.token_urlsafe(32)

    pending_codes[code] = True

    return redirect(
        url_for(
            "auth_callback",
            code=code,
            state=state,
        )
    )


@app.get("/mock-cognito/logout")
def mock_cognito_logout():
    return redirect("/")


if __name__ == "__main__":
    app.config.update(
        AUTH_DISABLED=False,
        SECRET_KEY=secrets.token_hex(32),
        SESSION_COOKIE_SECURE=False,
        APP_BASE_URL="http://localhost:5000",
    )

    with (
        patch(
            "web.app.create_login_request",
            side_effect=mock_create_login_request,
        ),
        patch(
            "web.app.exchange_code",
            side_effect=mock_exchange_code,
        ),
        patch(
            "web.app.verify_id_token",
            side_effect=mock_verify_id_token,
        ),
        patch(
            "web.app.get_logout_url",
            return_value="/mock-cognito/logout",
        ),
        patch(
            "web.app.list_ready_videos",
            side_effect=mock_list_videos,
        ),
        patch(
            "web.app.get_video",
            side_effect=mock_get_video,
        ),
        patch(
            "web.app.increment_views",
            side_effect=mock_increment_views,
        ),
        patch("web.app.create_video") as mock_create,
        patch(
            "web.app.generate_upload_url",
            return_value="/mock-upload",
        ),
    ):
        mock_create.side_effect = lambda *args, **kwargs: print("Mock create_video:", args, kwargs)

        app.run(port=5000, debug=False)

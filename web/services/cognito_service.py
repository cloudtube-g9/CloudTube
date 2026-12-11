import base64
import hashlib
import hmac
import secrets
from urllib.parse import urlencode

import jwt
import requests
from flask import current_app


def get_domain() -> str:
    domain = current_app.config["COGNITO_DOMAIN"].rstrip("/")

    if not domain:
        raise ValueError("Cognito domain is not configured")

    if not domain.startswith("https://"):
        domain = f"https://{domain}"

    return domain


def get_issuer() -> str:
    region = current_app.config["AWS_REGION"]
    pool_id = current_app.config["COGNITO_USER_POOL_ID"]

    return f"https://cognito-idp.{region}.amazonaws.com/{pool_id}"


def get_callback_url() -> str:
    base_url = current_app.config["APP_BASE_URL"].rstrip("/")

    return f"{base_url}/auth/callback"


def create_login_request() -> tuple[str, dict]:
    state = secrets.token_urlsafe(32)
    nonce = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(64)

    digest = hashlib.sha256(verifier.encode()).digest()

    challenge = base64.urlsafe_b64encode(digest).decode().rstrip("=")

    params = {
        "response_type": "code",
        "client_id": current_app.config["COGNITO_CLIENT_ID"],
        "redirect_uri": get_callback_url(),
        "scope": "openid",
        "state": state,
        "nonce": nonce,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }

    url = f"{get_domain()}/oauth2/authorize?{urlencode(params)}"

    return url, {
        "state": state,
        "nonce": nonce,
        "verifier": verifier,
    }


def exchange_code(code: str, verifier: str) -> dict:
    response = requests.post(
        f"{get_domain()}/oauth2/token",
        data={
            "grant_type": "authorization_code",
            "client_id": current_app.config["COGNITO_CLIENT_ID"],
            "code": code,
            "redirect_uri": get_callback_url(),
            "code_verifier": verifier,
        },
        timeout=10,
    )

    response.raise_for_status()

    return response.json()


def verify_id_token(token: str, nonce: str) -> dict:
    issuer = get_issuer()

    jwks_client = jwt.PyJWKClient(
        f"{issuer}/.well-known/jwks.json",
        timeout=10,
    )

    signing_key = jwks_client.get_signing_key_from_jwt(token)

    claims = jwt.decode(
        token,
        signing_key.key,
        algorithms=["RS256"],
        audience=current_app.config["COGNITO_CLIENT_ID"],
        issuer=issuer,
        options={
            "require": [
                "exp",
                "iat",
                "sub",
                "iss",
                "aud",
            ],
        },
    )

    if claims.get("token_use") != "id":
        raise ValueError("Invalid token type")

    token_nonce = claims.get("nonce")

    if not isinstance(token_nonce, str):
        raise ValueError("Missing nonce")

    if not hmac.compare_digest(token_nonce, nonce):
        raise ValueError("Invalid nonce")

    return claims


def get_logout_url() -> str:
    params = {
        "client_id": current_app.config["COGNITO_CLIENT_ID"],
        "logout_uri": (current_app.config["APP_BASE_URL"].rstrip("/") + "/"),
    }

    return f"{get_domain()}/logout?{urlencode(params)}"

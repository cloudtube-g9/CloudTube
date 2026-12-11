import time

from flask import current_app, session


def get_current_user() -> dict | None:
    if current_app.config["AUTH_DISABLED"]:
        return {
            "sub": "local-dev-user",
            "username": "Local Developer",
        }

    user = session.get("user")

    if not isinstance(user, dict):
        return None

    if user.get("expires_at", 0) <= time.time():
        session.pop("user", None)
        return None

    return user

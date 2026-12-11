import hmac
from uuid import uuid4

from flask import Flask, redirect, render_template, request, session, url_for

from web.config import Config
from web.services.auth_service import get_current_user
from web.services.cognito_service import (
    create_login_request,
    exchange_code,
    get_logout_url,
    verify_id_token,
)
from web.services.dynamodb_service import (
    create_video,
    delete_video,
    get_video,
    increment_views,
    list_ready_videos,
)
from web.services.s3_service import (
    delete_video_files,
    generate_upload_url,
)

app = Flask(__name__)
app.config.from_object(Config)


@app.get("/")
def index():
    return render_template("index.html")


@app.get("/upload")
def upload():
    if get_current_user() is None:
        return redirect(url_for("login"))

    return render_template("upload.html")


@app.get("/watch/<video_id>")
def watch(video_id):
    try:
        item = get_video(video_id)

        if item is None or item["status"] != "READY":
            return "Video not available", 404

        user = get_current_user()

        can_delete = user is not None and item.get("owner_sub") == user["sub"]

        video = {
            "video_id": video_id,
            "title": item["title"],
            "views": int(item.get("views", 0)),
            "duration_sec": float(item.get("duration_sec", 0)),
            "playlist_url": f"/videos/{video_id}/master.m3u8",
            "thumbnail_url": f"/videos/{video_id}/thumb.jpg",
            "can_delete": can_delete,
        }

        return render_template("watch.html", video=video)

    except Exception:
        app.logger.exception("Failed to load video")

        return "Failed to load video", 500


@app.get("/healthz")
def healthz():
    return {"status": "ok"}, 200


@app.post("/api/uploads")
def create_upload():
    user = get_current_user()

    if user is None:
        return {"error": "Unauthorized"}, 401

    data = request.get_json(silent=True)

    if not isinstance(data, dict):
        return {"error": "Invalid JSON body"}, 400

    title = data.get("title")
    size_bytes = data.get("size_bytes")

    # 驗證影片標題
    if not isinstance(title, str):
        return {"error": "Invalid title"}, 400

    title = title.strip()

    if not 1 <= len(title) <= 100:
        return {"error": "Title must contain 1-100 characters"}, 400

    # 驗證影片大小
    if type(size_bytes) is not int or size_bytes <= 0:
        return {"error": "Invalid file size"}, 400

    if size_bytes > app.config["MAX_UPLOAD_SIZE"]:
        return {"error": "File exceeds maximum upload size"}, 400

    video_id = uuid4().hex

    # 本機測試使用的暫時身分
    owner_sub = user["sub"]

    try:
        upload_url = generate_upload_url(video_id)

        create_video(
            video_id=video_id,
            title=title,
            owner_sub=owner_sub,
            size_bytes=size_bytes,
        )

    except Exception:
        app.logger.exception("Failed to create upload")

        return {"error": "Failed to create upload"}, 500

    return {
        "video_id": video_id,
        "upload_url": upload_url,
    }, 201


@app.get("/api/videos")
def videos():
    try:
        items = list_ready_videos()

        result = []

        for item in items:
            video_id = item["video_id"]

            result.append(
                {
                    "video_id": video_id,
                    "title": item["title"],
                    "duration_sec": float(item.get("duration_sec", 0)),
                    "views": int(item.get("views", 0)),
                    "created_at": item["created_at"],
                    "thumbnail_url": f"/videos/{video_id}/thumb.jpg",
                    "playlist_url": f"/videos/{video_id}/master.m3u8",
                }
            )

        return {"videos": result}, 200

    except Exception:
        app.logger.exception("Failed to list videos")

        return {"error": "Failed to list videos"}, 500


@app.get("/api/videos/<video_id>")
def video_status(video_id):
    try:
        item = get_video(video_id)

        if item is None:
            return {"error": "Video not found"}, 404

        total = item.get("total_chunks")

        return {
            "video_id": video_id,
            "status": item["status"],
            "done": len(item.get("done_chunks", set())),
            "total": int(total) if total is not None else None,
            "error": item.get("error"),
        }, 200

    except Exception:
        app.logger.exception("Failed to get video status")

        return {"error": "Failed to get video status"}, 500


@app.post("/api/videos/<video_id>/view")
def record_view(video_id):
    try:
        if not increment_views(video_id):
            return {"error": "Video not available"}, 404

        return "", 204

    except Exception:
        app.logger.exception("Failed to record view")

        return {"error": "Failed to record view"}, 500


@app.get("/login")
def login():
    if app.config["AUTH_DISABLED"]:
        return redirect(url_for("index"))

    try:
        login_url, oauth_data = create_login_request()

        session["oauth"] = oauth_data

        return redirect(login_url)

    except Exception:
        app.logger.exception("Failed to initialize login")

        return {"error": "Login is unavailable"}, 500


@app.get("/auth/callback")
def auth_callback():
    if app.config["AUTH_DISABLED"]:
        return redirect(url_for("index"))

    oauth_data = session.pop("oauth", None)

    code = request.args.get("code")
    state = request.args.get("state")

    if request.args.get("error"):
        return {"error": "Login failed"}, 400

    if not oauth_data or not code or not state:
        return {"error": "Invalid login callback"}, 400

    if not hmac.compare_digest(
        state.encode(),
        oauth_data["state"].encode(),
    ):
        return {"error": "Invalid OAuth state"}, 400

    try:
        tokens = exchange_code(
            code,
            oauth_data["verifier"],
        )

        claims = verify_id_token(
            tokens["id_token"],
            oauth_data["nonce"],
        )

        session.clear()

        session["user"] = {
            "sub": claims["sub"],
            "username": claims.get(
                "cognito:username",
                claims["sub"],
            ),
            "expires_at": claims["exp"],
        }

        return redirect(url_for("index"))

    except Exception:
        app.logger.exception("Authentication failed")

        return {"error": "Authentication failed"}, 401


@app.get("/logout")
def logout():
    session.clear()

    if app.config["AUTH_DISABLED"]:
        return redirect(url_for("index"))

    try:
        return redirect(get_logout_url())

    except Exception:
        app.logger.exception("Failed to initialize logout")

        return redirect(url_for("index"))


@app.context_processor
def inject_current_user():
    return {
        "current_user": get_current_user(),
        "auth_disabled": app.config["AUTH_DISABLED"],
    }


@app.delete("/api/videos/<video_id>")
def remove_video(video_id):
    user = get_current_user()

    if user is None:
        return {"error": "Unauthorized"}, 401

    try:
        item = get_video(video_id)

        if item is None:
            return {"error": "Video not found"}, 404

        if item.get("owner_sub") != user["sub"]:
            return {"error": "Forbidden"}, 403

        if item["status"] not in {"READY", "FAILED"}:
            return {"error": "Video is still being processed"}, 409

        delete_video_files(video_id)

        if not delete_video(video_id, user["sub"]):
            return {"error": "Video changed during deletion"}, 409

        return "", 204

    except Exception:
        app.logger.exception("Failed to delete video")

        return {"error": "Failed to delete video"}, 500


if __name__ == "__main__":
    app.run(debug=True, port=5000)

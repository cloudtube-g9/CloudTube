from uuid import uuid4

from flask import Flask, render_template, request

from web.config import Config
from web.services.dynamodb_service import (
    create_video,
    get_video,
    increment_views,
    list_ready_videos,
)
from web.services.s3_service import generate_upload_url

app = Flask(__name__)
app.config.from_object(Config)


@app.get("/")
def index():
    return render_template("index.html")


@app.get("/upload")
def upload():
    return render_template("upload.html")


@app.get("/watch/<video_id>")
def watch(video_id):
    try:
        item = get_video(video_id)

        if item is None or item["status"] != "READY":
            return "Video not available", 404

        video = {
            "video_id": video_id,
            "title": item["title"],
            "views": int(item.get("views", 0)),
            "duration_sec": float(item.get("duration_sec", 0)),
            "playlist_url": f"/videos/{video_id}/master.m3u8",
            "thumbnail_url": f"/videos/{video_id}/thumb.jpg",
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
    # 暫時只允許本機開發模式
    if not app.config["AUTH_DISABLED"]:
        return {"error": "Authentication required"}, 401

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
    owner_sub = "local-dev-user"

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


if __name__ == "__main__":
    app.run(debug=True, port=5000)

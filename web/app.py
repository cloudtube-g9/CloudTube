from uuid import uuid4

from flask import Flask, render_template, request

from web.config import Config
from web.services.dynamodb_service import create_video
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
    return render_template("watch.html", video_id=video_id)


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


if __name__ == "__main__":
    app.run(debug=True, port=5000)

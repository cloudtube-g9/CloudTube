from unittest.mock import patch

from flask import Response, send_from_directory

from web.app import app

VIDEO_ID = "0123456789abcdef0123456789abcdef"

HLS_DIR = "/tmp/cloudtube-hls-test/videos"

poll_count = 0
views = 12


def mock_list_videos():
    return [
        {
            "video_id": VIDEO_ID,
            "title": "CloudTube HLS Test Video",
            "duration_sec": 30,
            "views": views,
            "created_at": "2026-12-11T08:00:00Z",
            "status": "READY",
        }
    ]


def mock_get_video(video_id):
    global poll_count

    if video_id == VIDEO_ID:
        return mock_list_videos()[0]

    poll_count += 1

    item = {"video_id": video_id}

    if poll_count == 1:
        item["status"] = "UPLOADING"

    elif poll_count == 2:
        item["status"] = "SPLITTING"

    elif poll_count < 8:
        item["status"] = "TRANSCODING"
        item["total_chunks"] = 10
        item["done_chunks"] = set(range((poll_count - 2) * 2))

    else:
        item["status"] = "READY"
        item["total_chunks"] = 10
        item["done_chunks"] = set(range(10))

    return item


def mock_increment_views(video_id):
    global views

    if video_id != VIDEO_ID:
        return False

    views += 1

    return True


@app.put("/mock-upload")
def mock_upload():
    global poll_count

    poll_count = 0

    return Response(status=200)


@app.get("/videos/<path:filename>")
def mock_hls(filename):
    return send_from_directory(HLS_DIR, filename)


if __name__ == "__main__":
    app.config["AUTH_DISABLED"] = True

    with (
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
        patch("web.app.create_video"),
        patch(
            "web.app.generate_upload_url",
            return_value="/mock-upload",
        ),
    ):
        app.run(port=5000, debug=False)

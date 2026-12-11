from unittest.mock import patch

from flask import Response

from web.app import app

VIDEO_ID = "0123456789abcdef0123456789abcdef"

poll_count = 0


def mock_list_videos():
    return [
        {
            "video_id": VIDEO_ID,
            "title": "CloudTube Test Video",
            "duration_sec": 150.5,
            "views": 12,
            "created_at": "2026-12-11T08:00:00Z",
            "status": "READY",
        },
        {
            "video_id": "abcdef0123456789abcdef0123456789",
            "title": "AWS Demo Video",
            "duration_sec": 320,
            "views": 5,
            "created_at": "2026-12-10T08:00:00Z",
            "status": "READY",
        },
    ]


def mock_get_video(video_id):
    global poll_count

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


@app.put("/mock-upload")
def mock_upload():
    global poll_count

    poll_count = 0

    return Response(status=200)


if __name__ == "__main__":
    app.config["AUTH_DISABLED"] = True

    with (
        patch("web.app.list_ready_videos", side_effect=mock_list_videos),
        patch("web.app.get_video", side_effect=mock_get_video),
        patch("web.app.create_video"),
        patch(
            "web.app.generate_upload_url",
            return_value="/mock-upload",
        ),
    ):
        app.run(port=5000, debug=False)

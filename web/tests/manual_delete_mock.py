from unittest.mock import patch

from web.app import app
from web.tests.manual_mock import (
    VIDEO_ID,
    mock_increment_views,
)

videos = {
    VIDEO_ID: {
        "video_id": VIDEO_ID,
        "title": "CloudTube Delete Test Video",
        "duration_sec": 30,
        "views": 12,
        "created_at": "2026-12-11T08:00:00Z",
        "status": "READY",
        "owner_sub": "local-dev-user",
    },
    "abcdef0123456789abcdef0123456789": {
        "video_id": "abcdef0123456789abcdef0123456789",
        "title": "Another User's Video",
        "duration_sec": 60,
        "views": 5,
        "created_at": "2026-12-10T08:00:00Z",
        "status": "READY",
        "owner_sub": "another-user",
    },
}


def mock_list_videos():
    return sorted(
        videos.values(),
        key=lambda video: video["created_at"],
        reverse=True,
    )


def mock_get_video(video_id):
    return videos.get(video_id)


def mock_delete_video_files(video_id):
    print(f"Mock S3 delete: uploads/{video_id}/")
    print(f"Mock S3 delete: chunks/{video_id}/")
    print(f"Mock S3 delete: videos/{video_id}/")


def mock_delete_video(video_id, owner_sub):
    video = videos.get(video_id)

    if video is None:
        return False

    if video["owner_sub"] != owner_sub:
        return False

    del videos[video_id]

    print(f"Mock DynamoDB delete: {video_id}")

    return True


if __name__ == "__main__":
    app.config.update(
        AUTH_DISABLED=True,
        SESSION_COOKIE_SECURE=False,
    )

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
        patch(
            "web.app.delete_video_files",
            side_effect=mock_delete_video_files,
        ),
        patch(
            "web.app.delete_video",
            side_effect=mock_delete_video,
        ),
        patch("web.app.create_video"),
        patch(
            "web.app.generate_upload_url",
            return_value="/mock-upload",
        ),
    ):
        app.run(
            host="127.0.0.1",
            port=5000,
            debug=False,
        )

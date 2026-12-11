from unittest.mock import patch

from web.app import app
from web.tests.manual_mock import (
    mock_get_video,
    mock_increment_views,
    mock_list_videos,
)

if __name__ == "__main__":
    app.config.update(
        AUTH_DISABLED=False,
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
        patch("web.app.create_video") as mock_create,
        patch(
            "web.app.generate_upload_url",
            return_value="/mock-upload",
        ),
    ):
        mock_create.side_effect = lambda *args, **kwargs: print("Mock create_video:", args, kwargs)

        app.run(
            host="127.0.0.1",
            port=5000,
            debug=False,
        )

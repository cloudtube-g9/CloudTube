from unittest.mock import patch

from web.services.dynamodb_service import (
    get_video,
    list_ready_videos,
)


@patch("web.services.dynamodb_service.get_videos_table")
def test_get_video(mock_table):
    table = mock_table.return_value

    table.get_item.return_value = {
        "Item": {
            "video_id": "video1",
            "status": "READY",
        }
    }

    result = get_video("video1")

    assert result["video_id"] == "video1"
    assert result["status"] == "READY"

    table.get_item.assert_called_once_with(
        Key={"video_id": "video1"},
        ConsistentRead=True,
    )


@patch("web.services.dynamodb_service.get_videos_table")
def test_get_video_not_found(mock_table):
    table = mock_table.return_value
    table.get_item.return_value = {}

    assert get_video("not-found") is None


@patch("web.services.dynamodb_service.get_videos_table")
def test_list_ready_videos_pagination(mock_table):
    table = mock_table.return_value

    table.scan.side_effect = [
        {
            "Items": [
                {
                    "video_id": "video1",
                    "status": "READY",
                    "created_at": "2026-12-10T08:00:00Z",
                }
            ],
            "LastEvaluatedKey": {
                "video_id": "video1",
            },
        },
        {
            "Items": [
                {
                    "video_id": "video2",
                    "status": "READY",
                    "created_at": "2026-12-11T08:00:00Z",
                }
            ]
        },
    ]

    result = list_ready_videos()

    assert len(result) == 2

    # 確認依照建立時間由新到舊排序
    assert result[0]["video_id"] == "video2"
    assert result[1]["video_id"] == "video1"

    # 確認有讀取第二頁
    assert table.scan.call_count == 2

    first_call = table.scan.call_args_list[0].kwargs
    second_call = table.scan.call_args_list[1].kwargs

    assert first_call["FilterExpression"] == "#status = :ready"

    assert first_call["ExpressionAttributeValues"] == {":ready": "READY"}

    assert second_call["ExclusiveStartKey"] == {"video_id": "video1"}


@patch("web.services.dynamodb_service.get_videos_table")
def test_list_ready_videos_empty(mock_table):
    table = mock_table.return_value
    table.scan.return_value = {"Items": []}

    assert list_ready_videos() == []

from unittest.mock import patch

import pytest

from web.services.dynamodb_service import (
    delete_video,
    get_video,
    increment_views,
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


@patch("web.services.dynamodb_service.get_videos_table")
def test_increment_views(mock_table):
    table = mock_table.return_value

    assert increment_views("video1") is True

    table.update_item.assert_called_once_with(
        Key={"video_id": "video1"},
        UpdateExpression="ADD #views :one",
        ConditionExpression=("attribute_exists(video_id) AND #status = :ready"),
        ExpressionAttributeNames={
            "#views": "views",
            "#status": "status",
        },
        ExpressionAttributeValues={
            ":one": 1,
            ":ready": "READY",
        },
    )


@patch("web.services.dynamodb_service.get_videos_table")
def test_increment_views_condition_failed(mock_table):
    table = mock_table.return_value

    class ConditionalCheckFailedException(Exception):
        pass

    table.meta.client.exceptions.ConditionalCheckFailedException = ConditionalCheckFailedException

    table.update_item.side_effect = ConditionalCheckFailedException()

    assert increment_views("video1") is False


@patch("web.services.dynamodb_service.get_videos_table")
def test_increment_views_database_error(mock_table):
    table = mock_table.return_value

    class ConditionalCheckFailedException(Exception):
        pass

    table.meta.client.exceptions.ConditionalCheckFailedException = ConditionalCheckFailedException

    table.update_item.side_effect = RuntimeError("Database error")

    with pytest.raises(RuntimeError):
        increment_views("video1")


@patch("web.services.dynamodb_service.get_videos_table")
def test_delete_video_success(mock_table):
    table = mock_table.return_value

    assert delete_video("video1", "user1") is True

    table.delete_item.assert_called_once_with(
        Key={"video_id": "video1"},
        ConditionExpression=("attribute_exists(video_id) AND owner_sub = :owner"),
        ExpressionAttributeValues={
            ":owner": "user1",
        },
    )


@patch("web.services.dynamodb_service.get_videos_table")
def test_delete_video_condition_failed(mock_table):
    table = mock_table.return_value

    class ConditionalCheckFailedException(Exception):
        pass

    table.meta.client.exceptions.ConditionalCheckFailedException = ConditionalCheckFailedException

    table.delete_item.side_effect = ConditionalCheckFailedException()

    assert delete_video("video1", "user1") is False


@patch("web.services.dynamodb_service.get_videos_table")
def test_delete_video_database_error(mock_table):
    table = mock_table.return_value

    class ConditionalCheckFailedException(Exception):
        pass

    table.meta.client.exceptions.ConditionalCheckFailedException = ConditionalCheckFailedException

    table.delete_item.side_effect = RuntimeError("Database error")

    with pytest.raises(RuntimeError):
        delete_video("video1", "user1")

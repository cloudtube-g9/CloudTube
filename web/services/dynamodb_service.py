from datetime import UTC, datetime

import boto3

from web.config import Config


def get_videos_table():
    dynamodb = boto3.resource(
        "dynamodb",
        region_name=Config.AWS_REGION,
    )

    return dynamodb.Table(Config.VIDEOS_TABLE)


def create_video(
    video_id: str,
    title: str,
    owner_sub: str,
    size_bytes: int,
) -> dict:
    table = get_videos_table()

    item = {
        "video_id": video_id,
        "title": title,
        "owner_sub": owner_sub,
        "size_bytes": size_bytes,
        "created_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "status": "UPLOADING",
        "views": 0,
    }

    table.put_item(
        Item=item,
        ConditionExpression="attribute_not_exists(video_id)",
    )

    return item


def get_video(video_id: str) -> dict | None:
    table = get_videos_table()

    response = table.get_item(
        Key={"video_id": video_id},
        ConsistentRead=True,
    )

    return response.get("Item")


def list_ready_videos() -> list[dict]:
    table = get_videos_table()

    scan_params = {
        "FilterExpression": "#status = :ready",
        "ExpressionAttributeNames": {
            "#status": "status",
        },
        "ExpressionAttributeValues": {
            ":ready": "READY",
        },
    }

    videos = []

    while True:
        response = table.scan(**scan_params)

        videos.extend(response.get("Items", []))

        last_key = response.get("LastEvaluatedKey")

        if not last_key:
            break

        scan_params["ExclusiveStartKey"] = last_key

    videos.sort(
        key=lambda video: video["created_at"],
        reverse=True,
    )

    return videos


def increment_views(video_id: str) -> bool:
    table = get_videos_table()

    try:
        table.update_item(
            Key={"video_id": video_id},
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

    except table.meta.client.exceptions.ConditionalCheckFailedException:
        return False

    return True


def delete_video(video_id: str, owner_sub: str) -> bool:
    table = get_videos_table()

    try:
        table.delete_item(
            Key={
                "video_id": video_id,
            },
            ConditionExpression=("attribute_exists(video_id) AND owner_sub = :owner"),
            ExpressionAttributeValues={
                ":owner": owner_sub,
            },
        )

    except table.meta.client.exceptions.ConditionalCheckFailedException:
        return False

    return True

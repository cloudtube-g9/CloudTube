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

import boto3
from botocore.config import Config as BotoConfig

from web.config import Config


def get_s3_client():
    return boto3.client(
        "s3",
        region_name=Config.AWS_REGION,
        config=BotoConfig(signature_version="s3v4"),
    )


def generate_upload_url(video_id: str) -> str:
    s3 = get_s3_client()

    object_key = f"uploads/{video_id}/source"

    return s3.generate_presigned_url(
        ClientMethod="put_object",
        Params={
            "Bucket": Config.RAW_BUCKET,
            "Key": object_key,
        },
        ExpiresIn=3600,
        HttpMethod="PUT",
    )


def delete_prefix(bucket: str, prefix: str) -> None:
    s3 = get_s3_client()

    paginator = s3.get_paginator("list_objects_v2")

    pages = paginator.paginate(
        Bucket=bucket,
        Prefix=prefix,
    )

    for page in pages:
        objects = [{"Key": item["Key"]} for item in page.get("Contents", [])]

        if not objects:
            continue

        response = s3.delete_objects(
            Bucket=bucket,
            Delete={
                "Objects": objects,
                "Quiet": True,
            },
        )

        if response.get("Errors"):
            raise RuntimeError(f"Failed to delete objects from {bucket}")


def delete_video_files(video_id: str) -> None:
    delete_prefix(
        Config.RAW_BUCKET,
        f"uploads/{video_id}/",
    )

    delete_prefix(
        Config.RAW_BUCKET,
        f"chunks/{video_id}/",
    )

    delete_prefix(
        Config.HLS_BUCKET,
        f"videos/{video_id}/",
    )

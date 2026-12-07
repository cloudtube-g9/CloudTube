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

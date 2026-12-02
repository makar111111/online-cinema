"""Private S3-compatible storage for account avatars."""

import os
from typing import Protocol

import boto3
from botocore.exceptions import ClientError
from botocore.config import Config


class AvatarStorage(Protocol):
    def put(self, key: str, body: bytes, content_type: str) -> None: ...

    def get(self, key: str) -> tuple[bytes, str]: ...

    def delete(self, key: str) -> None: ...


class S3AvatarStorage:
    def __init__(self) -> None:
        self.bucket = os.environ.get("AVATAR_STORAGE_BUCKET", "profile-avatars")
        endpoint = os.environ.get("AVATAR_STORAGE_ENDPOINT")
        access_key = os.environ.get("AVATAR_STORAGE_ACCESS_KEY")
        secret_key = os.environ.get("AVATAR_STORAGE_SECRET_KEY")
        if not all((endpoint, access_key, secret_key)):
            raise RuntimeError("Avatar storage is not configured")
        self.client = boto3.client(
            "s3",
            endpoint_url=endpoint,
            aws_access_key_id=access_key,
            aws_secret_access_key=secret_key,
            region_name="us-east-1",
            config=Config(signature_version="s3v4", s3={"addressing_style": "path"}),
        )

    def put(self, key: str, body: bytes, content_type: str) -> None:
        try:
            self.client.head_bucket(Bucket=self.bucket)
        except ClientError:
            try:
                self.client.create_bucket(Bucket=self.bucket)
            except ClientError as error:
                if error.response.get("Error", {}).get("Code") != "BucketAlreadyOwnedByYou":
                    raise
        self.client.put_object(
            Bucket=self.bucket, Key=key, Body=body, ContentType=content_type
        )

    def get(self, key: str) -> tuple[bytes, str]:
        result = self.client.get_object(Bucket=self.bucket, Key=key)
        try:
            return result["Body"].read(), result.get("ContentType", "application/octet-stream")
        finally:
            result["Body"].close()

    def delete(self, key: str) -> None:
        self.client.delete_object(Bucket=self.bucket, Key=key)


def get_avatar_storage() -> AvatarStorage:
    return S3AvatarStorage()

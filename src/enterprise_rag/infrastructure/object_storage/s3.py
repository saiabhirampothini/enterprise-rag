"""S3 adapter kept behind the application-owned object storage port."""

import asyncio
from collections.abc import AsyncIterator
from typing import Any, BinaryIO

from botocore.exceptions import BotoCoreError, ClientError

from enterprise_rag.application.errors import ObjectNotFound, StorageFailure
from enterprise_rag.application.ports import StoredObject


class S3ObjectStorage:
    def __init__(self, client: Any, bucket: str) -> None:
        self._client = client
        self._bucket = bucket

    async def upload(
        self, storage_key: str, content: BinaryIO, *, content_type: str
    ) -> StoredObject:
        try:
            content.seek(0)
            await asyncio.to_thread(
                self._client.upload_fileobj,
                content,
                self._bucket,
                storage_key,
                ExtraArgs={"ContentType": content_type},
            )
            response = await asyncio.to_thread(
                self._client.head_object, Bucket=self._bucket, Key=storage_key
            )
            return StoredObject(
                storage_key=storage_key,
                size_bytes=int(response["ContentLength"]),
                content_type=response.get("ContentType", content_type),
                etag=response.get("ETag"),
            )
        except (ClientError, BotoCoreError, OSError) as exc:
            raise StorageFailure("Object upload failed") from exc

    async def download(self, storage_key: str, destination: BinaryIO) -> None:
        try:
            await asyncio.to_thread(
                self._client.download_fileobj, self._bucket, storage_key, destination
            )
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") in {"404", "NoSuchKey", "NotFound"}:
                raise ObjectNotFound("Stored object does not exist") from exc
            raise StorageFailure("Object download failed") from exc
        except (BotoCoreError, OSError) as exc:
            raise StorageFailure("Object download failed") from exc

    async def delete(self, storage_key: str) -> None:
        try:
            await asyncio.to_thread(
                self._client.delete_object, Bucket=self._bucket, Key=storage_key
            )
        except (ClientError, BotoCoreError) as exc:
            raise StorageFailure("Object deletion failed") from exc

    async def exists(self, storage_key: str) -> bool:
        try:
            await asyncio.to_thread(self._client.head_object, Bucket=self._bucket, Key=storage_key)
            return True
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") in {"404", "NoSuchKey", "NotFound"}:
                return False
            raise StorageFailure("Object metadata lookup failed") from exc
        except BotoCoreError as exc:
            raise StorageFailure("Object metadata lookup failed") from exc


async def s3_client_resource(
    *, region: str, endpoint_url: str | None, profile: str | None
) -> AsyncIterator[Any]:
    """Create the boto3 client once for app lifetime and close it at shutdown."""
    import boto3
    from botocore.config import Config

    session = boto3.Session(profile_name=profile, region_name=region)
    client = session.client(
        "s3",
        endpoint_url=endpoint_url,
        config=Config(connect_timeout=3, read_timeout=30, retries={"max_attempts": 3}),
    )
    try:
        yield client
    finally:
        client.close()

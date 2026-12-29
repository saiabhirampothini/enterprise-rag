"""SQS adapter for versioned ingestion request events."""

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Any

from botocore.exceptions import BotoCoreError, ClientError

from enterprise_rag.application.errors import MessageConsumeFailure, MessagePublishFailure
from enterprise_rag.application.ports import (
    DocumentIngestionRequested,
    ReceivedMessage,
)


class SqsMessagePublisher:
    def __init__(self, client: Any, queue_url: str) -> None:
        self._client = client
        self._queue_url = queue_url

    async def publish(self, event: DocumentIngestionRequested) -> str:
        body = json.dumps(
            {
                "event_id": str(event.event_id),
                "event_type": event.event_type,
                "schema_version": event.schema_version,
                "tenant_id": str(event.tenant_id),
                "document_id": str(event.document_id),
                "document_version_id": str(event.document_version_id),
                "storage_key": event.storage_key,
                "correlation_id": event.correlation_id,
                "created_at": event.created_at.isoformat(),
            },
            separators=(",", ":"),
        )
        try:
            result = await asyncio.to_thread(
                self._client.send_message,
                QueueUrl=self._queue_url,
                MessageBody=body,
                MessageAttributes={
                    "event_type": {"DataType": "String", "StringValue": event.event_type},
                    "schema_version": {
                        "DataType": "Number",
                        "StringValue": str(event.schema_version),
                    },
                    "correlation_id": {
                        "DataType": "String",
                        "StringValue": event.correlation_id,
                    },
                },
            )
            return str(result["MessageId"])
        except (ClientError, BotoCoreError, KeyError) as exc:
            raise MessagePublishFailure("Ingestion request could not be published") from exc


class SqsMessageConsumer:
    """Long-poll an SQS queue and expose only transport-neutral message fields."""

    def __init__(self, client: Any, queue_url: str) -> None:
        self._client = client
        self._queue_url = queue_url

    async def receive_messages(
        self, *, max_messages: int, wait_seconds: int, visibility_timeout: int
    ) -> list[ReceivedMessage]:
        try:
            response = await asyncio.to_thread(
                self._client.receive_message,
                QueueUrl=self._queue_url,
                MaxNumberOfMessages=max_messages,
                WaitTimeSeconds=wait_seconds,
                VisibilityTimeout=visibility_timeout,
                AttributeNames=["ApproximateReceiveCount"],
            )
        except (ClientError, BotoCoreError) as exc:
            raise MessageConsumeFailure("Queue receive failed") from exc
        return [
            ReceivedMessage(
                message_id=message["MessageId"],
                receipt_handle=message["ReceiptHandle"],
                body=message["Body"],
                approximate_receive_count=int(
                    message.get("Attributes", {}).get("ApproximateReceiveCount", "1")
                ),
            )
            for message in response.get("Messages", [])
        ]

    async def delete_message(self, receipt_handle: str) -> None:
        try:
            await asyncio.to_thread(
                self._client.delete_message,
                QueueUrl=self._queue_url,
                ReceiptHandle=receipt_handle,
            )
        except (ClientError, BotoCoreError) as exc:
            raise MessageConsumeFailure("Queue acknowledgment failed") from exc

    async def change_visibility(self, receipt_handle: str, visibility_timeout: int) -> None:
        try:
            await asyncio.to_thread(
                self._client.change_message_visibility,
                QueueUrl=self._queue_url,
                ReceiptHandle=receipt_handle,
                VisibilityTimeout=visibility_timeout,
            )
        except (ClientError, BotoCoreError) as exc:
            raise MessageConsumeFailure("Queue visibility update failed") from exc


async def sqs_client_resource(
    *, region: str, endpoint_url: str | None, profile: str | None
) -> AsyncIterator[Any]:
    """Create the boto3 client once for app lifetime and close it at shutdown."""
    import boto3
    from botocore.config import Config

    session = boto3.Session(profile_name=profile, region_name=region)
    client = session.client(
        "sqs",
        endpoint_url=endpoint_url,
        config=Config(connect_timeout=3, read_timeout=30, retries={"max_attempts": 3}),
    )
    try:
        yield client
    finally:
        client.close()

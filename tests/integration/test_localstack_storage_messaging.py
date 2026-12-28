"""Opt-in integration checks for a LocalStack instance provisioned by Compose."""

import os
from datetime import UTC, datetime
from io import BytesIO
from uuid import uuid4

import boto3
import pytest

from enterprise_rag.application.ports import DocumentIngestionRequested
from enterprise_rag.infrastructure.messaging.sqs import SqsMessagePublisher
from enterprise_rag.infrastructure.object_storage.s3 import S3ObjectStorage

endpoint = os.getenv("LOCALSTACK_ENDPOINT")
pytestmark = pytest.mark.skipif(
    not endpoint, reason="Set LOCALSTACK_ENDPOINT to run LocalStack tests"
)


@pytest.mark.asyncio
async def test_localstack_s3_upload_download_delete_and_sqs_publish() -> None:
    assert endpoint is not None
    region = os.getenv("AWS_DEFAULT_REGION", "us-east-1")
    bucket = os.getenv("LOCALSTACK_DOCUMENTS_BUCKET", "enterprise-rag-documents")
    session = boto3.Session(
        aws_access_key_id="test",
        aws_secret_access_key="test",
        region_name=region,
    )
    s3 = session.client("s3", endpoint_url=endpoint)
    sqs = session.client("sqs", endpoint_url=endpoint)
    storage = S3ObjectStorage(s3, bucket)
    queue_url = sqs.get_queue_url(QueueName="document-ingestion")["QueueUrl"]
    publisher = SqsMessagePublisher(sqs, queue_url)
    key = f"integration/{uuid4()}/sample.txt"
    body = b"LocalStack port integration"
    try:
        stored = await storage.upload(key, BytesIO(body), content_type="text/plain")
        assert stored.size_bytes == len(body)
        destination = BytesIO()
        await storage.download(key, destination)
        assert destination.getvalue() == body
        assert await storage.exists(key)

        event = DocumentIngestionRequested(
            event_id=uuid4(),
            tenant_id=uuid4(),
            document_id=uuid4(),
            document_version_id=uuid4(),
            storage_key=key,
            correlation_id=str(uuid4()),
            created_at=datetime.now(UTC),
        )
        assert await publisher.publish(event)
        received = sqs.receive_message(
            QueueUrl=queue_url, MaxNumberOfMessages=1, MessageAttributeNames=["All"]
        ).get("Messages", [])
        assert received
        assert received[0]["MessageAttributes"]["event_type"]["StringValue"] == event.event_type
        sqs.delete_message(QueueUrl=queue_url, ReceiptHandle=received[0]["ReceiptHandle"])
    finally:
        await storage.delete(key)
        s3.close()
        sqs.close()

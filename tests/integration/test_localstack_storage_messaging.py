"""Opt-in integration checks for a LocalStack instance provisioned by Compose."""

import os
from datetime import UTC, datetime
from io import BytesIO
from uuid import uuid4

import boto3
import pytest

from enterprise_rag.application.ports import DocumentIngestionRequested
from enterprise_rag.infrastructure.messaging.sqs import SqsMessageConsumer, SqsMessagePublisher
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
    main_queue = sqs.get_queue_url(QueueName="document-ingestion")["QueueUrl"]
    queue_attributes = sqs.get_queue_attributes(
        QueueUrl=main_queue, AttributeNames=["RedrivePolicy", "VisibilityTimeout"]
    )["Attributes"]
    assert queue_attributes["VisibilityTimeout"] == "60"
    assert '"maxReceiveCount": "5"' in queue_attributes["RedrivePolicy"]
    queue_url = sqs.create_queue(QueueName=f"m5-port-test-{uuid4().hex[:12]}")["QueueUrl"]
    publisher = SqsMessagePublisher(sqs, queue_url)
    consumer = SqsMessageConsumer(sqs, queue_url)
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
        received = await consumer.receive_messages(
            max_messages=1, wait_seconds=1, visibility_timeout=10
        )
        assert received
        assert str(event.event_id) in received[0].body
        await consumer.delete_message(received[0].receipt_handle)
    finally:
        await storage.delete(key)
        sqs.delete_queue(QueueUrl=queue_url)
        s3.close()
        sqs.close()

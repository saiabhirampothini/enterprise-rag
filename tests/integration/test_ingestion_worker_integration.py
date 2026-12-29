"""Opt-in PostgreSQL + LocalStack ingestion path; uses a dedicated `_test` database."""

import os
from datetime import UTC, datetime
from io import BytesIO
from uuid import uuid4

import boto3
import pytest
import pytest_asyncio
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from enterprise_rag.application.ingestion import DocumentIngestionService
from enterprise_rag.application.ingestion_messages import DocumentIngestionEvent
from enterprise_rag.application.ports import DocumentIngestionRequested
from enterprise_rag.application.processing_pipeline import (
    ParserRegistry,
    RecursiveCharacterChunker,
    TextPreprocessor,
)
from enterprise_rag.application.worker import IngestionWorker
from enterprise_rag.domain.documents import Document, DocumentVersion, Tenant
from enterprise_rag.domain.processing import ProcessingStatus
from enterprise_rag.infrastructure.database.models import Base
from enterprise_rag.infrastructure.database.repositories import SqlAlchemyRepositoryFactory
from enterprise_rag.infrastructure.database.unit_of_work import SqlAlchemyUnitOfWork
from enterprise_rag.infrastructure.messaging.sqs import SqsMessageConsumer, SqsMessagePublisher
from enterprise_rag.infrastructure.object_storage.s3 import S3ObjectStorage
from enterprise_rag.infrastructure.parsers.docx import DocxDocumentParser
from enterprise_rag.infrastructure.parsers.pdf import PdfDocumentParser
from enterprise_rag.infrastructure.parsers.text import PlainTextDocumentParser

database_url = os.getenv("TEST_DATABASE_URL")
localstack_endpoint = os.getenv("LOCALSTACK_ENDPOINT")
pytestmark = pytest.mark.skipif(
    not database_url or not localstack_endpoint,
    reason="Set TEST_DATABASE_URL and LOCALSTACK_ENDPOINT for ingestion integration",
)


@pytest_asyncio.fixture
async def database():
    assert database_url is not None
    parsed = make_url(database_url)
    if parsed.drivername != "postgresql+asyncpg" or not (parsed.database or "").endswith("_test"):
        pytest.fail("TEST_DATABASE_URL must target a PostgreSQL database ending in _test")
    engine = create_async_engine(database_url, pool_pre_ping=True)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.drop_all)
        await connection.run_sync(Base.metadata.create_all)
    yield async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.drop_all)
    await engine.dispose()


@pytest.mark.asyncio
async def test_worker_consumes_message_and_persists_chunk_artifact(database) -> None:
    assert localstack_endpoint is not None
    region = os.getenv("AWS_DEFAULT_REGION", "us-east-1")
    bucket = os.getenv("LOCALSTACK_DOCUMENTS_BUCKET", "enterprise-rag-documents")
    cloud = boto3.Session(
        aws_access_key_id="test", aws_secret_access_key="test", region_name=region
    )
    s3_client = cloud.client("s3", endpoint_url=localstack_endpoint)
    sqs_client = cloud.client("sqs", endpoint_url=localstack_endpoint)
    storage = S3ObjectStorage(s3_client, bucket)
    queue_name = f"m5-ingestion-test-{uuid4().hex[:12]}"
    queue_url = sqs_client.create_queue(QueueName=queue_name)["QueueUrl"]
    consumer = SqsMessageConsumer(sqs_client, queue_url)
    publisher = SqsMessagePublisher(sqs_client, queue_url)
    source_key = f"integration/{uuid4()}/source.txt"
    source_body = b"Integration heading\n\nA durable chunk artifact is required for M6."
    sessions = database

    async def make_uow() -> SqlAlchemyUnitOfWork:
        return SqlAlchemyUnitOfWork(sessions, SqlAlchemyRepositoryFactory())

    tenant = Tenant.create("Ingestion integration", f"ingest-{uuid4().hex[:10]}")
    document = Document.register(tenant.id, "integration-doc", "Integration", "upload://source")
    version = DocumentVersion.create(
        document.id,
        1,
        "sha256:integration",
        storage_key=source_key,
        content_type="text/plain",
        file_name="source.txt",
        size_bytes=len(source_body),
    )
    async with await make_uow() as unit_of_work:
        await unit_of_work.tenants.add(tenant)
        await unit_of_work.documents.add(document)
        await unit_of_work.versions.add(version)
        await unit_of_work.commit()

    await storage.upload(source_key, BytesIO(source_body), content_type="text/plain")
    event = DocumentIngestionEvent(
        event_id=uuid4(),
        event_type="document.ingestion_requested",
        schema_version=1,
        tenant_id=tenant.id,
        document_id=document.id,
        document_version_id=version.id,
        storage_key=source_key,
        correlation_id="worker-integration",
        created_at=datetime.now(UTC),
    )
    await publisher.publish(
        DocumentIngestionRequested(
            event_id=event.event_id,
            tenant_id=event.tenant_id,
            document_id=event.document_id,
            document_version_id=event.document_version_id,
            storage_key=event.storage_key,
            correlation_id=event.correlation_id,
            created_at=event.created_at,
        )
    )
    messages = await consumer.receive_messages(
        max_messages=1, wait_seconds=2, visibility_timeout=30
    )
    assert messages

    ingestion = DocumentIngestionService(
        unit_of_work_factory=make_uow,
        storage=storage,
        parsers=ParserRegistry(
            pdf_parser=PdfDocumentParser(),
            docx_parser=DocxDocumentParser(),
            text_parser=PlainTextDocumentParser(),
        ),
        preprocessor=TextPreprocessor(),
        chunker=RecursiveCharacterChunker(chunk_size=32, overlap=5),
        processing_revision="integration-v1",
        lease_seconds=90,
    )
    worker = IngestionWorker(
        consumer=consumer,
        ingestion=ingestion,
        concurrency=1,
        wait_seconds=1,
        visibility_timeout=30,
    )
    try:
        await worker._handle(messages[0])
        async with await make_uow() as unit_of_work:
            record = await unit_of_work.processings.get(version.id, "integration-v1")
        assert record is not None
        assert record.status is ProcessingStatus.COMPLETED
        assert record.artifact_key is not None
        assert record.chunk_count and record.chunk_count > 0
        artifact = BytesIO()
        await storage.download(record.artifact_key, artifact)
        assert b'"document_version_id"' in artifact.getvalue()
    finally:
        await storage.delete(source_key)
        if "record" in locals() and record and record.artifact_key:
            await storage.delete(record.artifact_key)
        sqs_client.delete_queue(QueueUrl=queue_url)
        s3_client.close()
        sqs_client.close()

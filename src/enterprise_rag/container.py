"""Composition root for application dependencies."""

from __future__ import annotations

from collections.abc import Iterator

from dependency_injector import containers, providers

from enterprise_rag.application.documents import DocumentManagementService
from enterprise_rag.application.indexing import DocumentIndexingService
from enterprise_rag.application.indexing_worker import IndexingWorker
from enterprise_rag.application.ingestion import DocumentIngestionService
from enterprise_rag.application.processing_pipeline import (
    ParserRegistry,
    RecursiveCharacterChunker,
    TextPreprocessor,
)
from enterprise_rag.application.readiness import ReadinessService
from enterprise_rag.application.uploads import DocumentUploadService
from enterprise_rag.application.worker import IngestionWorker
from enterprise_rag.config.settings import Settings
from enterprise_rag.infrastructure.database.connection import (
    create_session_factory,
    database_engine_resource,
)
from enterprise_rag.infrastructure.database.health import SqlAlchemyDatabaseHealthCheck
from enterprise_rag.infrastructure.database.repositories import SqlAlchemyRepositoryFactory
from enterprise_rag.infrastructure.database.unit_of_work import SqlAlchemyUnitOfWork
from enterprise_rag.infrastructure.embeddings.sentence_transformers import (
    SentenceTransformersEmbeddingProvider,
    sentence_transformer_model_resource,
)
from enterprise_rag.infrastructure.messaging.sqs import (
    SqsMessageConsumer,
    SqsMessagePublisher,
    sqs_client_resource,
)
from enterprise_rag.infrastructure.object_storage.s3 import S3ObjectStorage, s3_client_resource
from enterprise_rag.infrastructure.parsers.docx import DocxDocumentParser
from enterprise_rag.infrastructure.parsers.pdf import PdfDocumentParser
from enterprise_rag.infrastructure.parsers.text import PlainTextDocumentParser
from enterprise_rag.infrastructure.search.opensearch import (
    OpenSearchVectorIndex,
    opensearch_client_resource,
)
from enterprise_rag.observability.logging import configure_logging


def logging_resource(level: str) -> Iterator[None]:
    """Initialize process logging and yield until application shutdown."""
    configure_logging(level)
    yield


def parse_content_types(value: str) -> frozenset[str]:
    return frozenset(item.strip().lower() for item in value.split(",") if item.strip())


def configure_container(container: Container, settings: Settings | None = None) -> Settings:
    """Load validated settings into the provider graph for either process entrypoint."""
    configured_settings = settings or container.settings()
    config_values = configured_settings.model_dump()
    config_values["database_url"] = (
        configured_settings.database_url.get_secret_value()
        if configured_settings.database_url
        else None
    )
    container.config.from_dict(config_values)
    return configured_settings


class Container(containers.DeclarativeContainer):
    """Application composition root."""

    settings = providers.Singleton(Settings)
    config = providers.Configuration()
    logging = providers.Resource(logging_resource, level=config.log_level)
    database_engine = providers.Resource(
        database_engine_resource,
        database_url=config.database_url,
        pool_size=config.database_pool_size,
        max_overflow=config.database_max_overflow,
    )
    s3_endpoint_url = providers.Selector(
        config.cloud_backend,
        localstack=config.localstack_endpoint_url,
        aws=config.aws_endpoint_url,
    )
    sqs_endpoint_url = providers.Selector(
        config.cloud_backend,
        localstack=config.localstack_endpoint_url,
        aws=config.aws_endpoint_url,
    )
    s3_client = providers.Resource(
        s3_client_resource,
        region=config.aws_region,
        endpoint_url=s3_endpoint_url,
        profile=config.aws_profile,
    )
    sqs_client = providers.Resource(
        sqs_client_resource,
        region=config.aws_region,
        endpoint_url=sqs_endpoint_url,
        profile=config.aws_profile,
    )
    object_storage = providers.Factory(
        S3ObjectStorage, client=s3_client, bucket=config.documents_bucket
    )
    message_publisher = providers.Factory(
        SqsMessagePublisher, client=sqs_client, queue_url=config.sqs_queue_url
    )
    message_consumer = providers.Factory(
        SqsMessageConsumer, client=sqs_client, queue_url=config.sqs_queue_url
    )
    indexing_message_publisher = providers.Factory(
        SqsMessagePublisher, client=sqs_client, queue_url=config.indexing_queue_url
    )
    indexing_message_consumer = providers.Factory(
        SqsMessageConsumer, client=sqs_client, queue_url=config.indexing_queue_url
    )
    session_factory = providers.Factory(create_session_factory, engine=database_engine)
    repository_factory = providers.Factory(SqlAlchemyRepositoryFactory)
    unit_of_work = providers.Factory(
        SqlAlchemyUnitOfWork,
        session_factory=session_factory,
        repository_factory=repository_factory,
    )
    document_management_service = providers.Factory(
        DocumentManagementService,
        unit_of_work_factory=unit_of_work.provider,
    )
    document_upload_service = providers.Factory(
        DocumentUploadService,
        documents=document_management_service,
        storage=object_storage,
        publisher=message_publisher,
        max_upload_bytes=config.max_upload_bytes,
        allowed_content_types=providers.Callable(
            parse_content_types,
            config.allowed_upload_content_types,
        ),
    )
    pdf_document_parser = providers.Singleton(PdfDocumentParser)
    docx_document_parser = providers.Singleton(DocxDocumentParser)
    text_document_parser = providers.Singleton(PlainTextDocumentParser)
    parser_registry = providers.Singleton(
        ParserRegistry,
        pdf_parser=pdf_document_parser,
        docx_parser=docx_document_parser,
        text_parser=text_document_parser,
    )
    text_preprocessor = providers.Singleton(TextPreprocessor)
    chunker = providers.Factory(
        RecursiveCharacterChunker,
        chunk_size=config.chunk_size,
        overlap=config.chunk_overlap,
    )
    document_ingestion_service = providers.Factory(
        DocumentIngestionService,
        unit_of_work_factory=unit_of_work.provider,
        storage=object_storage,
        parsers=parser_registry,
        preprocessor=text_preprocessor,
        chunker=chunker,
        processing_revision=config.processing_revision,
        lease_seconds=config.processing_lease_seconds,
        indexing_publisher=indexing_message_publisher,
    )
    ingestion_worker = providers.Factory(
        IngestionWorker,
        consumer=message_consumer,
        ingestion=document_ingestion_service,
        concurrency=config.worker_concurrency,
        wait_seconds=config.sqs_wait_time_seconds,
        visibility_timeout=config.sqs_visibility_timeout_seconds,
    )
    readiness_service = providers.Factory(
        ReadinessService,
        database=providers.Factory(SqlAlchemyDatabaseHealthCheck, engine=database_engine),
    )
    embedding_model_resource = providers.Resource(
        sentence_transformer_model_resource,
        model_identifier=config.embedding_model,
        model_revision=config.embedding_model_revision,
        device=config.embedding_device,
    )
    embedding_provider = providers.Singleton(
        SentenceTransformersEmbeddingProvider,
        model=embedding_model_resource,
        model_identifier=config.embedding_model,
        model_revision=config.embedding_model_revision,
    )
    opensearch_client = providers.Resource(
        opensearch_client_resource,
        endpoint_url=config.opensearch_endpoint_url,
        username=config.opensearch_username,
        password=config.opensearch_password,
        cloud_backend=config.cloud_backend,
        region=config.aws_region,
        profile=config.aws_profile,
        verify_certs=config.opensearch_verify_certs,
        timeout_seconds=config.opensearch_timeout_seconds,
        max_retries=config.opensearch_max_retries,
    )
    vector_index = providers.Factory(
        OpenSearchVectorIndex,
        client=opensearch_client,
        index_name=config.opensearch_index_name,
    )
    document_indexing_service = providers.Factory(
        DocumentIndexingService,
        unit_of_work_factory=unit_of_work.provider,
        storage=object_storage,
        embeddings=embedding_provider,
        vector_index=vector_index,
        batch_size=config.embedding_batch_size,
        processing_revision=config.processing_revision,
        lease_seconds=config.indexing_lease_seconds,
    )
    indexing_worker = providers.Factory(
        IndexingWorker,
        consumer=indexing_message_consumer,
        indexing=document_indexing_service,
        concurrency=config.indexing_concurrency,
        wait_seconds=config.sqs_wait_time_seconds,
        visibility_timeout=config.sqs_visibility_timeout_seconds,
    )


async def initialize_resources(container: Container, names: tuple[str, ...]) -> None:
    """Start only process-relevant Resource providers, preserving worker isolation."""
    from inspect import isawaitable

    for name in names:
        result = getattr(container, name).init()
        if isawaitable(result):
            await result


async def shutdown_resources(container: Container, names: tuple[str, ...]) -> None:
    from inspect import isawaitable

    for name in reversed(names):
        result = getattr(container, name).shutdown()
        if isawaitable(result):
            await result

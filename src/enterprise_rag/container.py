"""Composition root for application dependencies."""

from collections.abc import Iterator

from dependency_injector import containers, providers

from enterprise_rag.application.documents import DocumentManagementService
from enterprise_rag.application.readiness import ReadinessService
from enterprise_rag.application.uploads import DocumentUploadService
from enterprise_rag.config.settings import Settings
from enterprise_rag.infrastructure.database.connection import (
    create_session_factory,
    database_engine_resource,
)
from enterprise_rag.infrastructure.database.health import SqlAlchemyDatabaseHealthCheck
from enterprise_rag.infrastructure.database.repositories import SqlAlchemyRepositoryFactory
from enterprise_rag.infrastructure.database.unit_of_work import SqlAlchemyUnitOfWork
from enterprise_rag.infrastructure.messaging.sqs import SqsMessagePublisher, sqs_client_resource
from enterprise_rag.infrastructure.object_storage.s3 import S3ObjectStorage, s3_client_resource
from enterprise_rag.observability.logging import configure_logging


def logging_resource(level: str) -> Iterator[None]:
    """Initialize process logging and yield until application shutdown."""
    configure_logging(level)
    yield


def parse_content_types(value: str) -> frozenset[str]:
    return frozenset(item.strip().lower() for item in value.split(",") if item.strip())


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
    readiness_service = providers.Factory(
        ReadinessService,
        database=providers.Factory(SqlAlchemyDatabaseHealthCheck, engine=database_engine),
    )

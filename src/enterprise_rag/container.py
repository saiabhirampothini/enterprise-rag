"""Composition root for application dependencies."""

from collections.abc import Iterator

from dependency_injector import containers, providers

from enterprise_rag.application.documents import DocumentManagementService
from enterprise_rag.application.readiness import ReadinessService
from enterprise_rag.config.settings import Settings
from enterprise_rag.infrastructure.database.connection import (
    create_session_factory,
    database_engine_resource,
)
from enterprise_rag.infrastructure.database.health import SqlAlchemyDatabaseHealthCheck
from enterprise_rag.infrastructure.database.repositories import SqlAlchemyRepositoryFactory
from enterprise_rag.infrastructure.database.unit_of_work import SqlAlchemyUnitOfWork
from enterprise_rag.observability.logging import configure_logging


def logging_resource(level: str) -> Iterator[None]:
    """Initialize process logging and yield until application shutdown."""
    configure_logging(level)
    yield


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
    readiness_service = providers.Factory(
        ReadinessService,
        database=providers.Factory(SqlAlchemyDatabaseHealthCheck, engine=database_engine),
    )

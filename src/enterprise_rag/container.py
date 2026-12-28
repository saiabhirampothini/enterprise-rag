"""Composition root for application dependencies."""

from collections.abc import Iterator

from dependency_injector import containers, providers

from enterprise_rag.config.settings import Settings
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

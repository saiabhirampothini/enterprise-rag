"""Application-owned dependency contracts."""

from types import TracebackType
from typing import Protocol, Self

from enterprise_rag.domain.repositories import (
    DocumentChunkRepository,
    DocumentRepository,
    DocumentVersionRepository,
    TenantRepository,
)


class UnitOfWork(Protocol):
    tenants: TenantRepository
    documents: DocumentRepository
    versions: DocumentVersionRepository
    chunks: DocumentChunkRepository

    async def __aenter__(self) -> Self: ...

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None: ...

    async def commit(self) -> None: ...

    async def rollback(self) -> None: ...


class DatabaseHealthCheck(Protocol):
    async def is_available(self) -> bool: ...

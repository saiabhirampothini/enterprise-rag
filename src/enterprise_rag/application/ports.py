"""Application-owned dependency contracts."""

from dataclasses import dataclass
from datetime import datetime
from types import TracebackType
from typing import BinaryIO, Protocol, Self
from uuid import UUID

from enterprise_rag.domain.repositories import (
    DocumentChunkRepository,
    DocumentProcessingRepository,
    DocumentRepository,
    DocumentVersionRepository,
    TenantRepository,
)


class UnitOfWork(Protocol):
    tenants: TenantRepository
    documents: DocumentRepository
    versions: DocumentVersionRepository
    chunks: DocumentChunkRepository
    processings: DocumentProcessingRepository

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


@dataclass(frozen=True)
class StoredObject:
    storage_key: str
    size_bytes: int
    content_type: str
    etag: str | None = None


@dataclass(frozen=True)
class DocumentIngestionRequested:
    event_id: UUID
    tenant_id: UUID
    document_id: UUID
    document_version_id: UUID
    storage_key: str
    correlation_id: str
    created_at: datetime
    event_type: str = "document.ingestion_requested"
    schema_version: int = 1


class ObjectStorage(Protocol):
    async def upload(
        self, storage_key: str, content: BinaryIO, *, content_type: str
    ) -> StoredObject: ...

    async def download(self, storage_key: str, destination: BinaryIO) -> None: ...

    async def delete(self, storage_key: str) -> None: ...

    async def exists(self, storage_key: str) -> bool: ...


class MessagePublisher(Protocol):
    async def publish(self, event: DocumentIngestionRequested) -> str: ...


@dataclass(frozen=True)
class ReceivedMessage:
    message_id: str
    receipt_handle: str
    body: str
    approximate_receive_count: int


class MessageConsumer(Protocol):
    async def receive_messages(
        self, *, max_messages: int, wait_seconds: int, visibility_timeout: int
    ) -> list[ReceivedMessage]: ...

    async def delete_message(self, receipt_handle: str) -> None: ...

    async def change_visibility(self, receipt_handle: str, visibility_timeout: int) -> None: ...

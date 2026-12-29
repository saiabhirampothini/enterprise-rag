"""Application-owned dependency contracts."""

from dataclasses import dataclass
from datetime import datetime
from types import TracebackType
from typing import BinaryIO, Protocol, Self
from uuid import UUID

from enterprise_rag.domain.conversation_repository import ConversationRepository
from enterprise_rag.domain.repositories import (
    DocumentChunkRepository,
    DocumentIndexingRepository,
    DocumentProcessingRepository,
    DocumentRepository,
    DocumentVersionRepository,
    TenantRepository,
)


class UnitOfWork(Protocol):
    tenants: TenantRepository
    conversations: ConversationRepository
    documents: DocumentRepository
    versions: DocumentVersionRepository
    chunks: DocumentChunkRepository
    processings: DocumentProcessingRepository
    indexings: DocumentIndexingRepository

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


@dataclass(frozen=True)
class DocumentIndexingRequested:
    event_id: UUID
    tenant_id: UUID
    document_id: UUID
    document_version_id: UUID
    chunk_artifact_key: str
    processing_revision: str
    correlation_id: str
    created_at: datetime
    event_type: str = "document.indexing_requested"
    schema_version: int = 1


class ObjectStorage(Protocol):
    async def upload(
        self, storage_key: str, content: BinaryIO, *, content_type: str
    ) -> StoredObject: ...

    async def download(self, storage_key: str, destination: BinaryIO) -> None: ...

    async def delete(self, storage_key: str) -> None: ...

    async def exists(self, storage_key: str) -> bool: ...


class MessagePublisher(Protocol):
    async def publish(
        self, event: DocumentIngestionRequested | DocumentIndexingRequested
    ) -> str: ...


@dataclass(frozen=True)
class IndexedChunk:
    chunk_id: str
    chunk_index: int
    tenant_id: str
    document_id: str
    document_version_id: str
    text: str
    embedding: tuple[float, ...]
    source_metadata: dict[str, str | int | float | bool | None]
    embedding_model: str
    embedding_model_revision: str
    processing_revision: str
    is_active: bool = False


@dataclass(frozen=True)
class BulkItemFailure:
    document_id: str
    retryable: bool
    reason: str


@dataclass(frozen=True)
class BulkIndexResult:
    indexed_ids: tuple[str, ...]
    failures: tuple[BulkItemFailure, ...]


@dataclass(frozen=True)
class VectorSearchResult:
    document_id: str
    score: float
    fields: dict[str, object]


class EmbeddingProvider(Protocol):
    @property
    def dimension(self) -> int: ...

    @property
    def model_identifier(self) -> str: ...

    @property
    def model_revision(self) -> str: ...

    @property
    def max_tokens(self) -> int: ...

    def embed(self, text: str) -> tuple[float, ...]: ...

    def embed_batch(self, texts: list[str]) -> list[tuple[float, ...]]: ...


class EmbeddingInputTooLong(ValueError):
    """Input text exceeds the selected model's token limit."""


class VectorIndexConfigurationError(RuntimeError):
    """A provisioned index does not match the embedding configuration."""


class VectorIndexPort(Protocol):
    @property
    def index_name(self) -> str: ...

    async def ensure_index(self, dimension: int) -> None: ...

    async def index_chunk(self, chunk: IndexedChunk) -> None: ...

    async def bulk_index(self, chunks: list[IndexedChunk]) -> BulkIndexResult: ...

    async def activate_document_version(
        self, *, tenant_id: str, document_id: str, document_version_id: str
    ) -> None: ...

    async def search(
        self, vector: tuple[float, ...], *, tenant_id: str, limit: int
    ) -> list[VectorSearchResult]: ...

    async def delete_documents(self, document_ids: list[str]) -> int: ...

    async def document_exists(self, document_id: str) -> bool: ...

    async def refresh(self) -> None: ...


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

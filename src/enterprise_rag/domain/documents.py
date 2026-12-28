"""Document management domain entities and invariants."""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from uuid import UUID, uuid4

from enterprise_rag.domain.errors import ConcurrentModification, DomainValidationError
from enterprise_rag.domain.value_objects import TenantSlug


def _required(value: str, field_name: str) -> str:
    normalized = value.strip()
    if not normalized:
        raise DomainValidationError(f"{field_name} must not be empty")
    return normalized


@dataclass
class Tenant:
    id: UUID
    name: str
    slug: TenantSlug
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def __post_init__(self) -> None:
        self.name = _required(self.name, "name")
        if len(self.name) > 200:
            raise DomainValidationError("tenant name exceeds its maximum length")
        if isinstance(self.slug, str):
            self.slug = TenantSlug(self.slug)

    @classmethod
    def create(cls, name: str, slug: str) -> Tenant:
        return cls(id=uuid4(), name=name, slug=TenantSlug(slug))


class DocumentStatus(StrEnum):
    REGISTERED = "registered"
    PROCESSING = "processing"
    READY = "ready"
    FAILED = "failed"
    ARCHIVED = "archived"


@dataclass
class Document:
    id: UUID
    tenant_id: UUID
    external_id: str
    title: str
    source_uri: str
    status: DocumentStatus = DocumentStatus.REGISTERED
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    revision: int = 1

    def __post_init__(self) -> None:
        self.external_id = _required(self.external_id, "external_id")
        self.title = _required(self.title, "title")
        self.source_uri = _required(self.source_uri, "source_uri")
        try:
            self.status = DocumentStatus(self.status)
        except ValueError as exc:
            raise DomainValidationError(f"Unsupported document status: {self.status}") from exc
        if self.revision < 1:
            raise DomainValidationError("revision must be positive")
        if len(self.external_id) > 200 or len(self.title) > 500 or len(self.source_uri) > 2048:
            raise DomainValidationError("document metadata exceeds its maximum length")

    @classmethod
    def register(cls, tenant_id: UUID, external_id: str, title: str, source_uri: str) -> Document:
        now = datetime.now(UTC)
        return cls(
            id=uuid4(),
            tenant_id=tenant_id,
            external_id=external_id,
            title=title,
            source_uri=source_uri,
            created_at=now,
            updated_at=now,
        )

    def transition_to(self, status: DocumentStatus) -> None:
        allowed = {
            DocumentStatus.REGISTERED: {DocumentStatus.PROCESSING, DocumentStatus.ARCHIVED},
            DocumentStatus.PROCESSING: {
                DocumentStatus.READY,
                DocumentStatus.FAILED,
                DocumentStatus.ARCHIVED,
            },
            DocumentStatus.READY: {DocumentStatus.PROCESSING, DocumentStatus.ARCHIVED},
            DocumentStatus.FAILED: {DocumentStatus.PROCESSING, DocumentStatus.ARCHIVED},
            DocumentStatus.ARCHIVED: set(),
        }
        if status not in allowed[self.status]:
            raise DomainValidationError(
                f"Cannot transition document from {self.status} to {status}"
            )
        self.status = status
        self.updated_at = datetime.now(UTC)
        self.revision += 1

    def update_metadata(
        self,
        *,
        title: str | None,
        source_uri: str | None,
        expected_revision: int,
    ) -> None:
        if expected_revision != self.revision:
            raise ConcurrentModification(f"Document {self.id} has changed")
        if self.status is DocumentStatus.ARCHIVED:
            raise DomainValidationError("Archived documents cannot be changed")
        if title is None and source_uri is None:
            raise DomainValidationError("At least one document metadata field must change")
        new_title = self.title if title is None else _required(title, "title")
        new_source_uri = (
            self.source_uri if source_uri is None else _required(source_uri, "source_uri")
        )
        if len(new_title) > 500 or len(new_source_uri) > 2048:
            raise DomainValidationError("document metadata exceeds its maximum length")
        self.title = new_title
        self.source_uri = new_source_uri
        self.updated_at = datetime.now(UTC)
        self.revision += 1


@dataclass(frozen=True)
class DocumentVersion:
    id: UUID
    document_id: UUID
    version_number: int
    source_checksum: str
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    storage_key: str | None = None
    content_type: str | None = None
    file_name: str | None = None
    size_bytes: int | None = None

    def __post_init__(self) -> None:
        if self.version_number < 1:
            raise DomainValidationError("version_number must be positive")
        if not _required(self.source_checksum, "source_checksum"):
            raise DomainValidationError("source_checksum must not be empty")
        if len(self.source_checksum) > 256:
            raise DomainValidationError("source_checksum exceeds its maximum length")

    @classmethod
    def create(
        cls,
        document_id: UUID,
        version_number: int,
        source_checksum: str,
        *,
        storage_key: str | None = None,
        content_type: str | None = None,
        file_name: str | None = None,
        size_bytes: int | None = None,
    ) -> DocumentVersion:
        if size_bytes is not None and size_bytes < 0:
            raise DomainValidationError("size_bytes must not be negative")
        return cls(
            uuid4(),
            document_id,
            version_number,
            source_checksum,
            storage_key=storage_key,
            content_type=content_type,
            file_name=file_name,
            size_bytes=size_bytes,
        )


@dataclass(frozen=True)
class DocumentChunk:
    id: UUID
    document_version_id: UUID
    chunk_index: int
    content: str
    search_record_id: str | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def __post_init__(self) -> None:
        if self.chunk_index < 0:
            raise DomainValidationError("chunk_index must not be negative")
        if not _required(self.content, "content"):
            raise DomainValidationError("content must not be empty")
        if self.search_record_id is not None:
            _required(self.search_record_id, "search_record_id")

    @classmethod
    def create(
        cls,
        document_version_id: UUID,
        chunk_index: int,
        content: str,
        search_record_id: str | None = None,
    ) -> DocumentChunk:
        return cls(uuid4(), document_version_id, chunk_index, content, search_record_id)

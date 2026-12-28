"""Document management domain entities and invariants."""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from uuid import UUID, uuid4


def _required(value: str, field_name: str) -> str:
    normalized = value.strip()
    if not normalized:
        raise ValueError(f"{field_name} must not be empty")
    return normalized


@dataclass
class Tenant:
    id: UUID
    name: str
    slug: str
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def __post_init__(self) -> None:
        self.name = _required(self.name, "name")
        self.slug = _required(self.slug, "slug").lower()
        if any(character not in "abcdefghijklmnopqrstuvwxyz0123456789-" for character in self.slug):
            raise ValueError("slug may contain only lowercase letters, digits, and hyphens")

    @classmethod
    def create(cls, name: str, slug: str) -> Tenant:
        return cls(id=uuid4(), name=name, slug=slug)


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

    def __post_init__(self) -> None:
        self.external_id = _required(self.external_id, "external_id")
        self.title = _required(self.title, "title")
        self.source_uri = _required(self.source_uri, "source_uri")
        self.status = DocumentStatus(self.status)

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
            raise ValueError(f"Cannot transition document from {self.status} to {status}")
        self.status = status
        self.updated_at = datetime.now(UTC)


@dataclass(frozen=True)
class DocumentVersion:
    id: UUID
    document_id: UUID
    version_number: int
    source_checksum: str
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def __post_init__(self) -> None:
        if self.version_number < 1:
            raise ValueError("version_number must be positive")
        if not _required(self.source_checksum, "source_checksum"):
            raise ValueError("source_checksum must not be empty")

    @classmethod
    def create(
        cls, document_id: UUID, version_number: int, source_checksum: str
    ) -> DocumentVersion:
        return cls(uuid4(), document_id, version_number, source_checksum)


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
            raise ValueError("chunk_index must not be negative")
        if not _required(self.content, "content"):
            raise ValueError("content must not be empty")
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

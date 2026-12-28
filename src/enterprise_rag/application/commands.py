"""Request-independent application commands and pagination result."""

from dataclasses import dataclass
from uuid import UUID

from enterprise_rag.domain.documents import Document


@dataclass(frozen=True)
class CreateTenantCommand:
    name: str
    slug: str


@dataclass(frozen=True)
class RegisterDocumentCommand:
    tenant_id: UUID
    external_id: str
    title: str
    source_uri: str


@dataclass(frozen=True)
class UpdateDocumentMetadataCommand:
    document_id: UUID
    tenant_id: UUID
    expected_revision: int
    title: str | None = None
    source_uri: str | None = None


@dataclass(frozen=True)
class CreateDocumentVersionCommand:
    document_id: UUID
    tenant_id: UUID
    version_number: int
    source_checksum: str
    storage_key: str | None = None
    content_type: str | None = None
    file_name: str | None = None
    size_bytes: int | None = None


@dataclass(frozen=True)
class DocumentPage:
    items: list[Document]
    offset: int
    limit: int

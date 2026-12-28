"""Application-facing errors translated by inbound adapters."""

from enterprise_rag.domain.errors import (
    ConcurrentModification,
    DocumentNotFound,
    DomainError,
    DomainValidationError,
    DuplicateDocument,
    DuplicateDocumentVersion,
    DuplicateTenantSlug,
    TenantDocumentNotFound,
    TenantNotFound,
)

__all__ = [
    "ConcurrentModification",
    "DocumentNotFound",
    "DomainError",
    "DomainValidationError",
    "DuplicateDocument",
    "DuplicateDocumentVersion",
    "DuplicateTenantSlug",
    "TenantDocumentNotFound",
    "TenantNotFound",
]


class StorageFailure(Exception):
    """An object storage operation failed."""


class ObjectNotFound(StorageFailure):
    """The requested object does not exist."""


class MessagePublishFailure(Exception):
    """An ingestion message could not be published."""


class UploadRejected(Exception):
    """Uploaded file metadata or size violates configured policy."""

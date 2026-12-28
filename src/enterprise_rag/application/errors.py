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

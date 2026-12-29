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


class InvalidIngestionMessage(Exception):
    """A queue message is malformed or uses an unsupported schema."""


class PermanentIngestionFailure(Exception):
    """The source document cannot be processed successfully without a change."""

    def __init__(self, failure_code: str) -> None:
        self.failure_code = failure_code
        super().__init__(failure_code)


class RetryableIngestionFailure(Exception):
    """A temporary dependency failure should be retried by SQS redelivery."""


class ProcessingAlreadyInProgress(RetryableIngestionFailure):
    """Another worker owns a live durable processing lease."""


class MessageConsumeFailure(Exception):
    """SQS receive, delete, or visibility update failed."""

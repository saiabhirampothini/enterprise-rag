"""Domain errors with stable identifiers for application and HTTP translation."""


class DomainError(Exception):
    code = "domain_error"


class DomainValidationError(DomainError, ValueError):
    code = "domain_validation_error"


class TenantNotFound(DomainError):
    code = "tenant_not_found"


class DocumentNotFound(DomainError):
    code = "document_not_found"


class TenantDocumentNotFound(DocumentNotFound):
    """The document is absent or does not belong to the supplied tenant."""


class DuplicateTenantSlug(DomainError):
    code = "duplicate_tenant_slug"


class DuplicateDocument(DomainError):
    code = "duplicate_document"


class DuplicateDocumentVersion(DomainError):
    code = "duplicate_document_version"


class ConcurrentModification(DomainError):
    code = "concurrent_modification"


class DuplicateProcessingRecord(DomainError):
    code = "duplicate_processing_record"

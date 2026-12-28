from uuid import uuid4

import pytest

from enterprise_rag.domain.documents import (
    Document,
    DocumentChunk,
    DocumentStatus,
    DocumentVersion,
    Tenant,
)


def test_tenant_normalizes_slug_and_rejects_invalid_slug() -> None:
    tenant = Tenant.create("Example", "Example-Co")

    assert tenant.slug.value == "example-co"
    with pytest.raises(ValueError, match="slug"):
        Tenant.create("Bad", "bad slug")


def test_document_status_transitions_enforce_lifecycle() -> None:
    document = Document.register(uuid4(), "external-1", "Terms", "file:///terms.pdf")
    document.transition_to(DocumentStatus.PROCESSING)
    document.transition_to(DocumentStatus.READY)
    document.transition_to(DocumentStatus.ARCHIVED)

    assert document.status is DocumentStatus.ARCHIVED
    with pytest.raises(ValueError, match="Cannot transition"):
        document.transition_to(DocumentStatus.READY)


def test_version_and_chunk_validate_indices() -> None:
    document_id = uuid4()
    with pytest.raises(ValueError, match="positive"):
        DocumentVersion.create(document_id, 0, "sha256:abc")
    with pytest.raises(ValueError, match="negative"):
        DocumentChunk.create(uuid4(), -1, "chunk")

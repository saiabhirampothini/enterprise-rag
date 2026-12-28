from types import TracebackType
from typing import Self
from uuid import UUID

import pytest

from enterprise_rag.application.commands import (
    CreateDocumentVersionCommand,
    CreateTenantCommand,
    RegisterDocumentCommand,
    UpdateDocumentMetadataCommand,
)
from enterprise_rag.application.documents import DocumentManagementService
from enterprise_rag.domain.documents import Document, DocumentVersion, Tenant
from enterprise_rag.domain.errors import (
    ConcurrentModification,
    DuplicateDocument,
    DuplicateDocumentVersion,
    DuplicateTenantSlug,
    TenantDocumentNotFound,
    TenantNotFound,
)
from enterprise_rag.domain.value_objects import TenantSlug


class MemoryTenantRepository:
    def __init__(self) -> None:
        self.items: dict[UUID, Tenant] = {}

    async def add(self, tenant: Tenant) -> None:
        self.items[tenant.id] = tenant

    async def get(self, tenant_id: UUID) -> Tenant | None:
        return self.items.get(tenant_id)

    async def get_by_slug(self, slug: TenantSlug) -> Tenant | None:
        return next((tenant for tenant in self.items.values() if tenant.slug == slug), None)


class MemoryDocumentRepository:
    def __init__(self) -> None:
        self.items: dict[UUID, Document] = {}

    async def add(self, document: Document) -> None:
        self.items[document.id] = document

    async def get(self, document_id: UUID) -> Document | None:
        return self.items.get(document_id)

    async def get_for_tenant(self, tenant_id: UUID, external_id: str) -> Document | None:
        return next(
            (
                document
                for document in self.items.values()
                if document.tenant_id == tenant_id and document.external_id == external_id
            ),
            None,
        )

    async def list_for_tenant(
        self, tenant_id: UUID, *, offset: int = 0, limit: int = 100
    ) -> list[Document]:
        documents = sorted(
            (document for document in self.items.values() if document.tenant_id == tenant_id),
            key=lambda document: (document.created_at, str(document.id)),
        )
        return documents[offset : offset + limit]

    async def update(self, document: Document) -> None:
        self.items[document.id] = document


class MemoryVersionRepository:
    def __init__(self) -> None:
        self.items: dict[UUID, DocumentVersion] = {}

    async def add(self, version: DocumentVersion) -> None:
        self.items[version.id] = version

    async def get_version(self, document_id: UUID, version_number: int) -> DocumentVersion | None:
        return next(
            (
                version
                for version in self.items.values()
                if version.document_id == document_id and version.version_number == version_number
            ),
            None,
        )

    async def list_for_document(self, document_id: UUID) -> list[DocumentVersion]:
        return sorted(
            (version for version in self.items.values() if version.document_id == document_id),
            key=lambda version: version.version_number,
        )


class MemoryUnitOfWork:
    def __init__(self) -> None:
        self.tenants = MemoryTenantRepository()
        self.documents = MemoryDocumentRepository()
        self.versions = MemoryVersionRepository()
        self.chunks = object()
        self.commits = 0

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        return None

    async def commit(self) -> None:
        self.commits += 1

    async def rollback(self) -> None:
        return None


@pytest.mark.asyncio
async def test_document_service_coordinates_tenant_document_and_version_use_cases() -> None:
    uow = MemoryUnitOfWork()

    async def make_uow() -> MemoryUnitOfWork:
        return uow

    service = DocumentManagementService(make_uow)
    tenant = await service.create_tenant(CreateTenantCommand("Example", "example"))
    document = await service.register_document(
        RegisterDocumentCommand(tenant.id, "terms-v1", "Terms", "file:///terms.pdf")
    )
    version = await service.create_document_version(
        CreateDocumentVersionCommand(document.id, tenant.id, 1, "sha256:abc")
    )
    assert version.version_number == 1

    updated = await service.update_document_metadata(
        UpdateDocumentMetadataCommand(
            document.id,
            tenant.id,
            expected_revision=1,
            title="Updated Terms",
        )
    )

    assert await service.get_tenant(tenant.id) == tenant
    assert await service.get_document(document.id, tenant.id) == updated
    assert (await service.list_documents(tenant.id, limit=1)).items == [updated]
    assert await service.get_document_versions(document.id, tenant.id) == [version]
    assert updated.title == "Updated Terms"
    assert updated.revision == 2
    assert uow.commits == 4


@pytest.mark.asyncio
async def test_document_service_rejects_duplicate_and_cross_tenant_operations() -> None:
    uow = MemoryUnitOfWork()

    async def make_uow() -> MemoryUnitOfWork:
        return uow

    service = DocumentManagementService(make_uow)
    tenant = await service.create_tenant(CreateTenantCommand("Example", "example"))
    other_tenant = await service.create_tenant(CreateTenantCommand("Other", "other"))
    command = RegisterDocumentCommand(tenant.id, "doc", "Document", "file:///doc.pdf")
    document = await service.register_document(command)

    with pytest.raises(DuplicateTenantSlug):
        await service.create_tenant(CreateTenantCommand("Again", "example"))
    with pytest.raises(DuplicateDocument):
        await service.register_document(command)
    await service.create_document_version(
        CreateDocumentVersionCommand(document.id, tenant.id, 1, "sha256:abc")
    )
    with pytest.raises(DuplicateDocumentVersion, match="already has version"):
        await service.create_document_version(
            CreateDocumentVersionCommand(document.id, tenant.id, 1, "sha256:duplicate")
        )
    with pytest.raises(TenantDocumentNotFound):
        await service.get_document(document.id, other_tenant.id)
    with pytest.raises(TenantNotFound):
        await service.list_documents(UUID(int=0))
    with pytest.raises(ConcurrentModification):
        await service.update_document_metadata(
            UpdateDocumentMetadataCommand(
                document.id, tenant.id, expected_revision=99, title="stale"
            )
        )

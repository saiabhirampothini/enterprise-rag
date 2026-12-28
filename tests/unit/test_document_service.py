from types import TracebackType
from typing import Self
from uuid import UUID

import pytest

from enterprise_rag.application.documents import DocumentManagementService
from enterprise_rag.domain.documents import Document, DocumentVersion, Tenant


class MemoryTenantRepository:
    def __init__(self) -> None:
        self.items: dict[UUID, Tenant] = {}

    async def add(self, tenant: Tenant) -> None:
        self.items[tenant.id] = tenant

    async def get(self, tenant_id: UUID) -> Tenant | None:
        return self.items.get(tenant_id)

    async def get_by_slug(self, slug: str) -> Tenant | None:
        return next((tenant for tenant in self.items.values() if tenant.slug == slug), None)

    async def delete(self, tenant_id: UUID) -> bool:
        return self.items.pop(tenant_id, None) is not None


class MemoryDocumentRepository:
    def __init__(self) -> None:
        self.items: dict[UUID, Document] = {}

    async def add(self, document: Document) -> None:
        self.items[document.id] = document

    async def get(self, document_id: UUID) -> Document | None:
        return self.items.get(document_id)


class MemoryVersions:
    async def add(self, version: DocumentVersion) -> None:
        return None


class MemoryUnitOfWork:
    def __init__(
        self, tenants: MemoryTenantRepository, documents: MemoryDocumentRepository
    ) -> None:
        self.tenants = tenants
        self.documents = documents
        self.versions = MemoryVersions()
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
async def test_document_service_uses_unit_of_work_and_repository_contracts() -> None:
    tenants = MemoryTenantRepository()
    documents = MemoryDocumentRepository()
    uow = MemoryUnitOfWork(tenants, documents)

    async def make_uow() -> MemoryUnitOfWork:
        return uow

    service = DocumentManagementService(make_uow)

    tenant = await service.create_tenant("Example", "example")
    document = await service.register_document(
        tenant.id, "terms-v1", "Terms", "s3://future-storage/terms.pdf"
    )
    found = await service.get_document(document.id)

    assert found == document
    assert uow.commits == 2

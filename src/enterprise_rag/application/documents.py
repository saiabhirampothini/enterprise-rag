"""Document management application use cases."""

from collections.abc import Awaitable, Callable
from uuid import UUID

from enterprise_rag.application.ports import UnitOfWork
from enterprise_rag.domain.documents import Document, DocumentVersion, Tenant


class DocumentManagementService:
    """Coordinate document operations inside explicit unit-of-work boundaries."""

    def __init__(self, unit_of_work_factory: Callable[[], Awaitable[UnitOfWork]]) -> None:
        self._unit_of_work_factory = unit_of_work_factory

    async def create_tenant(self, name: str, slug: str) -> Tenant:
        tenant = Tenant.create(name, slug)
        async with await self._unit_of_work_factory() as unit_of_work:
            await unit_of_work.tenants.add(tenant)
            await unit_of_work.commit()
        return tenant

    async def register_document(
        self,
        tenant_id: UUID,
        external_id: str,
        title: str,
        source_uri: str,
    ) -> Document:
        document = Document.register(tenant_id, external_id, title, source_uri)
        async with await self._unit_of_work_factory() as unit_of_work:
            if await unit_of_work.tenants.get(tenant_id) is None:
                raise LookupError(f"Tenant {tenant_id} does not exist")
            await unit_of_work.documents.add(document)
            await unit_of_work.commit()
        return document

    async def get_document(self, document_id: UUID) -> Document | None:
        async with await self._unit_of_work_factory() as unit_of_work:
            return await unit_of_work.documents.get(document_id)

    async def create_version(
        self,
        document_id: UUID,
        version_number: int,
        source_checksum: str,
    ) -> DocumentVersion:
        version = DocumentVersion.create(document_id, version_number, source_checksum)
        async with await self._unit_of_work_factory() as unit_of_work:
            if await unit_of_work.documents.get(document_id) is None:
                raise LookupError(f"Document {document_id} does not exist")
            await unit_of_work.versions.add(version)
            await unit_of_work.commit()
        return version

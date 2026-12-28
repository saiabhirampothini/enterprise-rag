"""Document management application use cases."""

from collections.abc import Awaitable, Callable
from uuid import UUID

from enterprise_rag.application.commands import (
    CreateDocumentVersionCommand,
    CreateTenantCommand,
    DocumentPage,
    RegisterDocumentCommand,
    UpdateDocumentMetadataCommand,
)
from enterprise_rag.application.ports import UnitOfWork
from enterprise_rag.domain.documents import Document, DocumentVersion, Tenant
from enterprise_rag.domain.errors import (
    DomainValidationError,
    DuplicateDocument,
    DuplicateDocumentVersion,
    DuplicateTenantSlug,
    TenantDocumentNotFound,
    TenantNotFound,
)


class DocumentManagementService:
    """Coordinate document operations inside explicit unit-of-work boundaries."""

    def __init__(self, unit_of_work_factory: Callable[[], Awaitable[UnitOfWork]]) -> None:
        self._unit_of_work_factory = unit_of_work_factory

    async def create_tenant(self, command: CreateTenantCommand) -> Tenant:
        tenant = Tenant.create(command.name, command.slug)
        async with await self._unit_of_work_factory() as unit_of_work:
            if await unit_of_work.tenants.get_by_slug(tenant.slug):
                raise DuplicateTenantSlug(f"Tenant slug '{tenant.slug}' already exists")
            await unit_of_work.tenants.add(tenant)
            await unit_of_work.commit()
        return tenant

    async def get_tenant(self, tenant_id: UUID) -> Tenant:
        async with await self._unit_of_work_factory() as unit_of_work:
            tenant = await unit_of_work.tenants.get(tenant_id)
        if tenant is None:
            raise TenantNotFound(f"Tenant {tenant_id} does not exist")
        return tenant

    async def register_document(self, command: RegisterDocumentCommand) -> Document:
        document = Document.register(
            command.tenant_id,
            command.external_id,
            command.title,
            command.source_uri,
        )
        async with await self._unit_of_work_factory() as unit_of_work:
            if await unit_of_work.tenants.get(command.tenant_id) is None:
                raise TenantNotFound(f"Tenant {command.tenant_id} does not exist")
            if await unit_of_work.documents.get_for_tenant(command.tenant_id, document.external_id):
                raise DuplicateDocument(
                    f"Document external ID '{document.external_id}' already exists for this tenant"
                )
            await unit_of_work.documents.add(document)
            await unit_of_work.commit()
        return document

    async def get_document(self, document_id: UUID, tenant_id: UUID) -> Document:
        async with await self._unit_of_work_factory() as unit_of_work:
            return await self._get_scoped_document(unit_of_work, document_id, tenant_id)

    async def list_documents(
        self, tenant_id: UUID, *, offset: int = 0, limit: int = 100
    ) -> DocumentPage:
        self._validate_pagination(offset, limit)
        async with await self._unit_of_work_factory() as unit_of_work:
            if await unit_of_work.tenants.get(tenant_id) is None:
                raise TenantNotFound(f"Tenant {tenant_id} does not exist")
            documents = await unit_of_work.documents.list_for_tenant(
                tenant_id, offset=offset, limit=limit
            )
        return DocumentPage(documents, offset, limit)

    async def update_document_metadata(self, command: UpdateDocumentMetadataCommand) -> Document:
        async with await self._unit_of_work_factory() as unit_of_work:
            document = await self._get_scoped_document(
                unit_of_work, command.document_id, command.tenant_id
            )
            document.update_metadata(
                title=command.title,
                source_uri=command.source_uri,
                expected_revision=command.expected_revision,
            )
            await unit_of_work.documents.update(document)
            await unit_of_work.commit()
        return document

    async def create_document_version(
        self, command: CreateDocumentVersionCommand
    ) -> DocumentVersion:
        async with await self._unit_of_work_factory() as unit_of_work:
            await self._get_scoped_document(unit_of_work, command.document_id, command.tenant_id)
            if await unit_of_work.versions.get_version(command.document_id, command.version_number):
                raise DuplicateDocumentVersion(
                    f"Document {command.document_id} already has version {command.version_number}"
                )
            version = DocumentVersion.create(
                command.document_id,
                command.version_number,
                command.source_checksum,
                storage_key=command.storage_key,
                content_type=command.content_type,
                file_name=command.file_name,
                size_bytes=command.size_bytes,
            )
            await unit_of_work.versions.add(version)
            await unit_of_work.commit()
        return version

    async def get_document_versions(
        self, document_id: UUID, tenant_id: UUID
    ) -> list[DocumentVersion]:
        async with await self._unit_of_work_factory() as unit_of_work:
            await self._get_scoped_document(unit_of_work, document_id, tenant_id)
            return await unit_of_work.versions.list_for_document(document_id)

    @staticmethod
    async def _get_scoped_document(
        unit_of_work: UnitOfWork, document_id: UUID, tenant_id: UUID
    ) -> Document:
        document = await unit_of_work.documents.get(document_id)
        if document is None or document.tenant_id != tenant_id:
            raise TenantDocumentNotFound(
                f"Document {document_id} does not exist for tenant {tenant_id}"
            )
        return document

    @staticmethod
    def _validate_pagination(offset: int, limit: int) -> None:
        if offset < 0:
            raise DomainValidationError("offset must not be negative")
        if not 1 <= limit <= 100:
            raise DomainValidationError("limit must be between 1 and 100")

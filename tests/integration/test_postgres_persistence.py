"""PostgreSQL integration tests. Never target a database without a `_test` suffix."""

import os
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    async_sessionmaker,
    create_async_engine,
)

from enterprise_rag.application.commands import (
    CreateTenantCommand,
    RegisterDocumentCommand,
    UpdateDocumentMetadataCommand,
)
from enterprise_rag.application.documents import DocumentManagementService
from enterprise_rag.domain.documents import Document, DocumentChunk, DocumentVersion, Tenant
from enterprise_rag.domain.errors import (
    ConcurrentModification,
    DuplicateDocument,
    DuplicateDocumentVersion,
    DuplicateTenantSlug,
    TenantDocumentNotFound,
)
from enterprise_rag.domain.processing import DocumentProcessing, ProcessingStatus
from enterprise_rag.domain.value_objects import TenantSlug
from enterprise_rag.infrastructure.database.models import Base
from enterprise_rag.infrastructure.database.repositories import SqlAlchemyRepositoryFactory
from enterprise_rag.infrastructure.database.unit_of_work import SqlAlchemyUnitOfWork


@pytest_asyncio.fixture
async def engine() -> AsyncIterator[AsyncEngine]:
    database_url = os.getenv("TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("Set TEST_DATABASE_URL to a dedicated PostgreSQL database ending in _test")
    parsed_url = make_url(database_url)
    if parsed_url.drivername != "postgresql+asyncpg" or not (parsed_url.database or "").endswith(
        "_test"
    ):
        pytest.fail(
            "TEST_DATABASE_URL must use postgresql+asyncpg and a database name ending in _test"
        )

    test_engine = create_async_engine(database_url, pool_pre_ping=True)
    async with test_engine.begin() as connection:
        await connection.run_sync(Base.metadata.drop_all)
        await connection.run_sync(Base.metadata.create_all)
    yield test_engine
    async with test_engine.begin() as connection:
        await connection.run_sync(Base.metadata.drop_all)
    await test_engine.dispose()


@pytest.fixture
def uow_factory(engine: AsyncEngine):
    sessions = async_sessionmaker(engine, expire_on_commit=False)

    async def make_unit_of_work() -> SqlAlchemyUnitOfWork:
        return SqlAlchemyUnitOfWork(sessions, SqlAlchemyRepositoryFactory())

    return make_unit_of_work


@pytest.mark.asyncio
async def test_repositories_persist_relationships_and_business_lookups(uow_factory) -> None:
    tenant = Tenant.create("Northwind", "northwind")
    document = Document.register(tenant.id, "contract-1", "Contract", "s3://source/contract.pdf")
    version = DocumentVersion.create(document.id, 1, "sha256:abc")
    chunk = DocumentChunk.create(version.id, 0, "Contract content", "search-record-1")

    async with await uow_factory() as unit_of_work:
        await unit_of_work.tenants.add(tenant)
        await unit_of_work.documents.add(document)
        await unit_of_work.versions.add(version)
        await unit_of_work.chunks.add(chunk)
        await unit_of_work.commit()

    async with await uow_factory() as unit_of_work:
        assert await unit_of_work.tenants.get_by_slug(TenantSlug("NORTHWIND")) == tenant
        assert await unit_of_work.documents.get_for_tenant(tenant.id, "contract-1") == document
        assert await unit_of_work.versions.get_version(document.id, 1) == version
        assert await unit_of_work.chunks.list_for_version(version.id) == [chunk]


@pytest.mark.asyncio
async def test_duplicate_version_and_invalid_tenant_are_rejected(uow_factory) -> None:
    tenant = Tenant.create("Tenant", "tenant")
    document = Document.register(tenant.id, "doc", "Document", "file:///doc.pdf")
    version = DocumentVersion.create(document.id, 1, "sha256:first")

    async with await uow_factory() as unit_of_work:
        await unit_of_work.tenants.add(tenant)
        await unit_of_work.documents.add(document)
        await unit_of_work.versions.add(version)
        await unit_of_work.commit()

    with pytest.raises(DuplicateDocumentVersion):
        async with await uow_factory() as unit_of_work:
            await unit_of_work.versions.add(
                DocumentVersion.create(document.id, 1, "sha256:duplicate")
            )
            await unit_of_work.commit()

    with pytest.raises(DuplicateTenantSlug):
        async with await uow_factory() as unit_of_work:
            await unit_of_work.tenants.add(Tenant.create("Again", tenant.slug.value))
            await unit_of_work.commit()

    with pytest.raises(DuplicateDocument):
        async with await uow_factory() as unit_of_work:
            await unit_of_work.documents.add(
                Document.register(tenant.id, document.external_id, "Duplicate", "file:///duplicate")
            )
            await unit_of_work.commit()

    with pytest.raises(IntegrityError):
        async with await uow_factory() as unit_of_work:
            await unit_of_work.documents.add(
                Document.register(uuid4(), "orphan", "Orphan", "file:///orphan.pdf")
            )
            await unit_of_work.commit()


@pytest.mark.asyncio
async def test_unit_of_work_rolls_back_without_commit(uow_factory) -> None:
    tenant = Tenant.create("Transient", "transient")
    async with await uow_factory() as unit_of_work:
        await unit_of_work.tenants.add(tenant)

    async with await uow_factory() as unit_of_work:
        assert await unit_of_work.tenants.get(tenant.id) is None


@pytest.mark.asyncio
async def test_application_service_enforces_tenant_scope_and_optimistic_revision(
    uow_factory,
) -> None:
    service = DocumentManagementService(uow_factory)
    tenant = await service.create_tenant(CreateTenantCommand("Scoped", "scoped"))
    other_tenant = await service.create_tenant(CreateTenantCommand("Other", "other"))
    document = await service.register_document(
        RegisterDocumentCommand(tenant.id, "scoped-doc", "Original", "file:///original")
    )

    with pytest.raises(TenantDocumentNotFound):
        await service.get_document(document.id, other_tenant.id)

    stale_uow = await uow_factory()
    async with stale_uow:
        stale_document = await stale_uow.documents.get(document.id)
        assert stale_document is not None
        await service.update_document_metadata(
            UpdateDocumentMetadataCommand(
                document.id, tenant.id, expected_revision=1, title="Current"
            )
        )
        with pytest.raises(ConcurrentModification):
            stale_document.update_metadata(title="Stale", source_uri=None, expected_revision=1)
            await stale_uow.documents.update(stale_document)
            await stale_uow.commit()


@pytest.mark.asyncio
async def test_duplicate_chunk_index_is_rejected(uow_factory) -> None:
    tenant = Tenant.create("Tenant", "chunk-tenant")
    document = Document.register(tenant.id, "doc", "Document", "file:///doc.pdf")
    version = DocumentVersion.create(document.id, 1, "sha256:abc")
    async with await uow_factory() as unit_of_work:
        await unit_of_work.tenants.add(tenant)
        await unit_of_work.documents.add(document)
        await unit_of_work.versions.add(version)
        await unit_of_work.chunks.add(DocumentChunk.create(version.id, 0, "one"))
        await unit_of_work.chunks.add(DocumentChunk.create(version.id, 0, "duplicate"))
        with pytest.raises(IntegrityError):
            await unit_of_work.commit()


@pytest.mark.asyncio
async def test_processing_attempt_and_artifact_metadata_are_durable(uow_factory) -> None:
    tenant = Tenant.create("Worker tenant", f"worker-{uuid4().hex[:10]}")
    document = Document.register(tenant.id, "worker-doc", "Worker document", "upload://worker")
    version = DocumentVersion.create(
        document.id,
        1,
        "sha256:worker",
        storage_key="documents/worker/source.txt",
        content_type="text/plain",
        file_name="source.txt",
        size_bytes=10,
    )
    processing = DocumentProcessing.create(version.id, "m5-v1")
    processing.claim(now=datetime.now(UTC), lease_seconds=60)

    async with await uow_factory() as unit_of_work:
        await unit_of_work.tenants.add(tenant)
        await unit_of_work.documents.add(document)
        await unit_of_work.versions.add(version)
        await unit_of_work.processings.add(processing)
        await unit_of_work.commit()

    async with await uow_factory() as unit_of_work:
        stored = await unit_of_work.processings.get(version.id, "m5-v1")
        assert stored is not None
        assert stored.status is ProcessingStatus.PROCESSING
        stored.complete(
            artifact_key="chunks/worker-doc/m5-v1.jsonl",
            chunk_count=3,
            now=datetime.now(UTC),
        )
        await unit_of_work.processings.update(stored)
        await unit_of_work.commit()

    async with await uow_factory() as unit_of_work:
        completed = await unit_of_work.processings.get(version.id, "m5-v1")
        assert completed is not None
        assert completed.status is ProcessingStatus.COMPLETED
        assert completed.chunk_count == 3
        assert completed.artifact_key == "chunks/worker-doc/m5-v1.jsonl"


@pytest.mark.asyncio
async def test_conversation_records_are_tenant_scoped(engine: AsyncEngine) -> None:
    from enterprise_rag.domain.conversations import Citation, Conversation, Message, MessageRole

    sessions = async_sessionmaker(engine, expire_on_commit=False)

    def uow():
        return SqlAlchemyUnitOfWork(sessions, SqlAlchemyRepositoryFactory())

    tenant = Tenant.create("Conversation tenant", "conversation-tenant")
    other = Tenant.create("Other", "conversation-other")
    conversation = Conversation.create(tenant.id, "Policy")
    citation = Citation(1, "doc", "version", "chunk", 2, "policy.pdf")
    message = Message.create(conversation.id, MessageRole.ASSISTANT, "Policy [1]", (citation,))
    async with uow() as transaction:
        await transaction.tenants.add(tenant)
        await transaction.tenants.add(other)
        await transaction.commit()
    async with uow() as transaction:
        await transaction.conversations.add(conversation)
        await transaction.commit()
    async with uow() as transaction:
        assert await transaction.conversations.get(tenant.id, conversation.id, for_update=True)
        assert await transaction.conversations.append(message, expected_last_id=None)
        await transaction.commit()
    async with uow() as transaction:
        assert await transaction.conversations.get(other.id, conversation.id) is None
        assert await transaction.conversations.list_for_tenant(other.id, 0, 10) == []
        assert await transaction.conversations.messages(conversation.id) == [message]

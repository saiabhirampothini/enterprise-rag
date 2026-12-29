"""SQLAlchemy Unit of Work implementation."""

from collections.abc import Callable
from types import TracebackType
from typing import Self

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm.exc import StaleDataError

from enterprise_rag.domain.errors import (
    ConcurrentModification,
    DuplicateDocument,
    DuplicateDocumentVersion,
    DuplicateProcessingRecord,
    DuplicateTenantSlug,
)
from enterprise_rag.infrastructure.database.repositories import (
    RepositorySet,
    SqlAlchemyRepositoryFactory,
)


class SqlAlchemyUnitOfWork:
    """Own one session and transaction, shared by all repositories in the unit."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        repository_factory: Callable[[AsyncSession], RepositorySet] | SqlAlchemyRepositoryFactory,
    ) -> None:
        self._session_factory = session_factory
        self._repository_factory = repository_factory
        self._session: AsyncSession | None = None
        self._committed = False

    async def __aenter__(self) -> Self:
        self._session = self._session_factory()
        try:
            await self._session.begin()
            repositories = self._repository_factory(self._session)
            self.conversations = repositories.conversations
            self.tenants = repositories.tenants
            self.documents = repositories.documents
            self.versions = repositories.versions
            self.chunks = repositories.chunks
            self.processings = repositories.processings
            self.indexings = repositories.indexings
            self._committed = False
            return self
        except BaseException:
            await self._session.close()
            self._session = None
            raise

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        if self._session is None:
            return
        try:
            if exc_type is not None or not self._committed:
                await self._session.rollback()
        finally:
            await self._session.close()
            self._session = None

    async def commit(self) -> None:
        if self._session is None:
            raise RuntimeError("Unit of Work is not active")
        try:
            await self._session.commit()
        except StaleDataError as exc:
            raise ConcurrentModification("A document changed during this transaction") from exc
        except IntegrityError as exc:
            constraint_name = getattr(getattr(exc.orig, "diag", None), "constraint_name", None)
            detail = f"{constraint_name or ''} {exc.orig}"
            if "uq_tenants_slug" in detail or "tenants.slug" in detail:
                raise DuplicateTenantSlug("Tenant slug already exists") from exc
            if (
                "uq_documents_tenant_external_id" in detail
                or "documents.tenant_id, documents.external_id" in detail
            ):
                raise DuplicateDocument(
                    "Document external ID already exists for this tenant"
                ) from exc
            if (
                "uq_document_versions_number" in detail
                or "document_versions.document_id, document_versions.version_number" in detail
            ):
                raise DuplicateDocumentVersion("Document version number already exists") from exc
            if "uq_document_processings_revision" in detail:
                raise DuplicateProcessingRecord(
                    "A processing record already exists for this document version and revision"
                ) from exc
            raise
        self._committed = True

    async def rollback(self) -> None:
        if self._session is None:
            raise RuntimeError("Unit of Work is not active")
        await self._session.rollback()
        self._committed = True

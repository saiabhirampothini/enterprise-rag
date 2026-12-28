"""SQLAlchemy Unit of Work implementation."""

from collections.abc import Callable
from types import TracebackType
from typing import Self

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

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
            self.tenants = repositories.tenants
            self.documents = repositories.documents
            self.versions = repositories.versions
            self.chunks = repositories.chunks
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
        await self._session.commit()
        self._committed = True

    async def rollback(self) -> None:
        if self._session is None:
            raise RuntimeError("Unit of Work is not active")
        await self._session.rollback()
        self._committed = True

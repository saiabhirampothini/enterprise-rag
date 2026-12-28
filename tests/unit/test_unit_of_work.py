import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from enterprise_rag.infrastructure.database.repositories import SqlAlchemyRepositoryFactory
from enterprise_rag.infrastructure.database.unit_of_work import SqlAlchemyUnitOfWork


@pytest.mark.asyncio
async def test_unit_of_work_closes_its_session(tmp_path) -> None:
    closed_sessions: list[bool] = []

    class TrackingSession(AsyncSession):
        async def close(self) -> None:
            closed_sessions.append(True)
            await super().close()

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'uow.sqlite3'}")
    sessions = async_sessionmaker(engine, class_=TrackingSession, expire_on_commit=False)
    unit_of_work = SqlAlchemyUnitOfWork(sessions, SqlAlchemyRepositoryFactory())

    async with unit_of_work:
        pass

    assert closed_sessions == [True]
    await engine.dispose()

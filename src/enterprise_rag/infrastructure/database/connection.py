"""Async database engine and session factory lifecycle."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)


@asynccontextmanager
async def database_engine_resource(
    database_url: str | None,
    pool_size: int,
    max_overflow: int,
) -> AsyncIterator[AsyncEngine]:
    """Create a pooled async engine and dispose it when the app shuts down."""
    if not database_url:
        raise RuntimeError("ENTERPRISE_RAG_DATABASE_URL must be configured")
    engine = create_async_engine(
        database_url,
        pool_pre_ping=True,
        pool_size=pool_size,
        max_overflow=max_overflow,
    )
    try:
        yield engine
    finally:
        await engine.dispose()


def create_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    """Create sessions with explicit transaction ownership and no expiration on commit."""
    return async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

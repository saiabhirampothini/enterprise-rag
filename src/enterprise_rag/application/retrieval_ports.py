"""Retrieval boundaries owned by the application."""

from typing import Protocol
from uuid import UUID

from enterprise_rag.domain.retrieval import RetrievalFilters, RetrievalHit, TenantContext


class SearchPort(Protocol):
    async def vector_search(
        self, vector: tuple[float, ...], filters: RetrievalFilters, limit: int
    ) -> list[RetrievalHit]: ...

    async def keyword_search(
        self, query: str, filters: RetrievalFilters, limit: int
    ) -> list[RetrievalHit]: ...


class RerankerPort(Protocol):
    async def rerank(self, query: str, candidates: list[RetrievalHit]) -> list[RetrievalHit]: ...


class TenantContextResolver(Protocol):
    def resolve(self, credential: str | None, tenant_id: UUID | None = None) -> TenantContext: ...

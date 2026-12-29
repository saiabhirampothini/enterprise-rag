"""Retrieval values independent of search infrastructure."""

from dataclasses import dataclass
from enum import StrEnum
from uuid import UUID


class SearchMode(StrEnum):
    VECTOR = "vector"
    KEYWORD = "keyword"
    HYBRID = "hybrid"


@dataclass(frozen=True)
class TenantContext:
    tenant_id: UUID


@dataclass(frozen=True)
class RetrievalFilters:
    tenant_id: UUID
    document_ids: tuple[UUID, ...] = ()
    document_version_ids: tuple[UUID, ...] = ()
    processing_revision: str | None = None
    embedding_model: str | None = None
    embedding_model_revision: str | None = None
    current_version_only: bool = True


@dataclass(frozen=True)
class RetrievalChunk:
    chunk_id: str
    document_id: str
    document_version_id: str
    text: str
    source_metadata: dict[str, str | int | float | bool | None]
    embedding_model: str
    embedding_model_revision: str
    processing_revision: str


@dataclass(frozen=True)
class RetrievalHit:
    chunk: RetrievalChunk
    score: float
    score_type: str
    rerank_score: float | None = None


@dataclass(frozen=True)
class RetrievalQuery:
    text: str
    mode: SearchMode
    top_k: int
    candidate_k: int
    filters: RetrievalFilters
    vector_k: int | None = None
    keyword_k: int | None = None

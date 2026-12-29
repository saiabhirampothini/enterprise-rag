"""HTTP adapter for tenant scoped retrieval."""

import re
from typing import Annotated, cast
from uuid import UUID, uuid4

from fastapi import APIRouter, Header, Request, Security
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field, field_validator

from enterprise_rag.application.retrieval import RetrievalService, TenantAuthenticationUnavailable
from enterprise_rag.application.retrieval_ports import TenantContextResolver
from enterprise_rag.domain.retrieval import RetrievalFilters, RetrievalQuery, SearchMode

retrieval_router = APIRouter(prefix="/retrieval", tags=["retrieval"])
bearer_scheme = HTTPBearer(auto_error=False)


class RetrievalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(min_length=1, max_length=2000)
    search_mode: SearchMode = SearchMode.HYBRID
    top_k: int = Field(default=5, ge=1, le=100)
    candidate_k: int | None = Field(default=None, ge=1, le=1000)
    document_ids: list[UUID] = Field(default_factory=list, max_length=100)
    document_version_ids: list[UUID] = Field(default_factory=list, max_length=100)
    processing_revision: str | None = Field(default=None, min_length=1, max_length=100)
    embedding_model: str | None = Field(default=None, min_length=1, max_length=200)
    embedding_model_revision: str | None = Field(default=None, min_length=1, max_length=200)
    current_version_only: bool = True

    @field_validator("query")
    @classmethod
    def strip_query(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Query must contain text")
        return value.strip()


class RetrievalResultResponse(BaseModel):
    chunk_id: str
    document_id: str
    document_version_id: str
    text: str
    score: float
    score_type: str
    rerank_score: float | None
    source_metadata: dict[str, str | int | float | bool | None]
    embedding_model: str
    embedding_model_revision: str
    processing_revision: str


class RetrievalResponse(BaseModel):
    correlation_id: str
    results: list[RetrievalResultResponse]


@retrieval_router.post("/search", response_model=RetrievalResponse)
async def search(
    payload: RetrievalRequest,
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Security(bearer_scheme)] = None,
    tenant_id: Annotated[UUID | None, Header(alias="X-Tenant-ID")] = None,
    correlation_id: Annotated[str | None, Header(alias="X-Correlation-ID")] = None,
) -> RetrievalResponse:
    if not hasattr(request.app.state, "retrieval_service"):
        raise TenantAuthenticationUnavailable()
    resolver = cast(TenantContextResolver, request.app.state.tenant_context_resolver)
    authorization = f"{credentials.scheme} {credentials.credentials}" if credentials else None
    tenant = resolver.resolve(authorization, tenant_id)
    correlation_id = (
        correlation_id
        if correlation_id and re.fullmatch(r"[A-Za-z0-9._-]{1,100}", correlation_id)
        else str(uuid4())
    )
    filters = RetrievalFilters(
        tenant_id=tenant.tenant_id,
        document_ids=tuple(payload.document_ids),
        document_version_ids=tuple(payload.document_version_ids),
        processing_revision=payload.processing_revision,
        embedding_model=payload.embedding_model,
        embedding_model_revision=payload.embedding_model_revision,
        current_version_only=payload.current_version_only,
    )
    query = RetrievalQuery(
        text=payload.query,
        mode=payload.search_mode,
        top_k=payload.top_k,
        candidate_k=payload.candidate_k
        or max(payload.top_k, request.app.state.retrieval_default_candidates),
        filters=filters,
    )
    service = cast(RetrievalService, request.app.state.retrieval_service)
    hits = await service.search(query, correlation_id)
    return RetrievalResponse(
        correlation_id=correlation_id,
        results=[
            RetrievalResultResponse(
                **vars(hit.chunk),
                score=hit.score,
                score_type=hit.score_type,
                rerank_score=hit.rerank_score,
            )
            for hit in hits
        ],
    )

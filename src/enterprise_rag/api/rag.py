"""HTTP endpoints for RAG and tenant scoped conversations."""

import re
from dataclasses import asdict
from datetime import datetime
from typing import Annotated, cast
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Header, Query, Request, Security, status
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, ConfigDict, Field, field_validator

from enterprise_rag.api.retrieval import bearer_scheme
from enterprise_rag.application.conversations import ConversationService
from enterprise_rag.application.rag import RagResult, RagService
from enterprise_rag.application.retrieval import TenantAuthenticationUnavailable
from enterprise_rag.application.retrieval_ports import TenantContextResolver
from enterprise_rag.domain.conversations import Conversation, Message
from enterprise_rag.domain.retrieval import RetrievalFilters, SearchMode, TenantContext

rag_router = APIRouter(tags=["rag"])


def resolve_tenant(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Security(bearer_scheme)] = None,
    tenant_id: Annotated[UUID | None, Header(alias="X-Tenant-ID")] = None,
) -> TenantContext:
    if not hasattr(request.app.state, "rag_service"):
        raise TenantAuthenticationUnavailable()
    resolver = cast(TenantContextResolver, request.app.state.tenant_context_resolver)
    credential = f"{credentials.scheme} {credentials.credentials}" if credentials else None
    return resolver.resolve(credential, tenant_id)


Tenant = Annotated[TenantContext, Depends(resolve_tenant)]


def correlation(value: str | None) -> str:
    return value if value and re.fullmatch(r"[A-Za-z0-9._-]{1,100}", value) else str(uuid4())


Correlation = Annotated[str | None, Header(alias="X-Correlation-ID")]


class RagRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(min_length=1, max_length=2000)
    search_mode: SearchMode = SearchMode.HYBRID
    top_k: int | None = Field(default=None, ge=1, le=100)
    rerank: bool | None = None
    document_ids: list[UUID] = Field(default_factory=list, max_length=100)
    document_version_ids: list[UUID] = Field(default_factory=list, max_length=100)
    processing_revision: str | None = Field(default=None, min_length=1, max_length=100)
    embedding_model: str | None = Field(default=None, min_length=1, max_length=200)
    embedding_model_revision: str | None = Field(default=None, min_length=1, max_length=200)

    @field_validator("query")
    @classmethod
    def validate_query(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Query must contain text")
        return value.strip()

    def filters(self, tenant: TenantContext) -> RetrievalFilters:
        return RetrievalFilters(
            tenant.tenant_id,
            tuple(self.document_ids),
            tuple(self.document_version_ids),
            self.processing_revision,
            self.embedding_model,
            self.embedding_model_revision,
        )


class TurnRequest(RagRequest):
    rewrite: bool = False


class ConversationCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=200)

    @field_validator("title")
    @classmethod
    def validate_title(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Title must contain text")
        return value.strip()


class CitationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    reference: int
    document_id: str
    document_version_id: str
    chunk_id: str
    page_number: int | None
    filename: str | None
    source_uri: str | None
    processing_revision: str | None


class RagResponse(BaseModel):
    answer: str
    citations: list[CitationResponse]
    model: str | None
    input_tokens: int | None
    output_tokens: int | None
    retrieved_count: int
    context_count: int
    reranked: bool
    correlation_id: str

    @classmethod
    def from_result(cls, result: RagResult, correlation_id: str) -> RagResponse:
        return cls(**asdict(result), correlation_id=correlation_id)


class ConversationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    tenant_id: UUID
    title: str
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_conversation(cls, conversation: Conversation) -> ConversationResponse:
        return cls.model_validate(conversation)


class MessageResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    conversation_id: UUID
    role: str
    content: str
    citations: list[CitationResponse]
    created_at: datetime

    @classmethod
    def from_message(cls, message: Message) -> MessageResponse:
        return cls.model_validate(message)


class TurnResponse(RagResponse):
    conversation_id: UUID
    user_message_id: UUID
    assistant_message_id: UUID


def rag_service(request: Request) -> RagService:
    return cast(RagService, request.app.state.rag_service)


def conversation_service(request: Request) -> ConversationService:
    return cast(ConversationService, request.app.state.conversation_service)


@rag_router.post("/rag/query", response_model=RagResponse)
async def query_rag(
    payload: RagRequest, request: Request, tenant: Tenant, correlation_id: Correlation = None
) -> RagResponse:
    cid = correlation(correlation_id)
    result = await rag_service(request).answer(
        payload.query,
        tenant,
        cid,
        mode=payload.search_mode,
        top_k=payload.top_k or request.app.state.rag_default_top_k,
        rerank=payload.rerank,
        filters=payload.filters(tenant),
    )
    return RagResponse.from_result(result, cid)


@rag_router.post(
    "/conversations", response_model=ConversationResponse, status_code=status.HTTP_201_CREATED
)
async def create_conversation(
    payload: ConversationCreate, request: Request, tenant: Tenant
) -> ConversationResponse:
    return ConversationResponse.from_conversation(
        await conversation_service(request).create(tenant, payload.title)
    )


@rag_router.get("/conversations", response_model=list[ConversationResponse])
async def list_conversations(
    request: Request,
    tenant: Tenant,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> list[ConversationResponse]:
    conversations = await conversation_service(request).list(tenant, offset, limit)
    return [ConversationResponse.from_conversation(c) for c in conversations]


@rag_router.get("/conversations/{conversation_id}/messages", response_model=list[MessageResponse])
async def list_messages(
    conversation_id: UUID,
    request: Request,
    tenant: Tenant,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> list[MessageResponse]:
    messages = await conversation_service(request).history(tenant, conversation_id, limit, offset)
    return [MessageResponse.from_message(m) for m in messages]


@rag_router.post("/conversations/{conversation_id}/messages", response_model=TurnResponse)
async def send_message(
    conversation_id: UUID,
    payload: TurnRequest,
    request: Request,
    tenant: Tenant,
    correlation_id: Correlation = None,
) -> TurnResponse:
    cid = correlation(correlation_id)
    turn = await conversation_service(request).respond(
        tenant,
        conversation_id,
        payload.query,
        cid,
        mode=payload.search_mode,
        top_k=payload.top_k or request.app.state.rag_default_top_k,
        rerank=payload.rerank,
        filters=payload.filters(tenant),
        rewrite=payload.rewrite,
    )
    result = RagResponse.from_result(turn.result, cid)
    return TurnResponse(
        **result.model_dump(),
        conversation_id=turn.conversation_id,
        user_message_id=turn.user_message_id,
        assistant_message_id=turn.assistant_message_id,
    )
